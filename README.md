<div align="center">
  <img src="qmdesk/assets/icon.png" width="96" alt="Quartermaster Desktop">

# Quartermaster Desktop

**Wardriving and counter-surveillance for Linux and Windows.**

Quartermaster’s live radio views, maps and logs in a desktop app.

<img src="docs/screenshots/wardrive.png" width="860" alt="The Wardrive page: numbers on top, the map with the heat line and heat map, and the live list">
</div>

## Install

On Windows 10 or 11 (x64), extract the [Windows ZIP](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases/latest/download/Quartermaster-Desktop-Windows-x64.zip) and open `Quartermaster-Desktop.exe` inside the extracted folder.
See [Windows setup and hardware support](docs/Install.md#windows-10-and-11).

On Parrot OS, Kali, Debian, Ubuntu, Raspberry Pi OS, Armbian, Fedora or Arch (Omarchy too), open a terminal, paste this line and press Enter:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash
```

It asks for your password, installs everything, and puts **Quartermaster Desktop** in your apps menu and on your
desktop. Reboot once if the installer added group permissions, so the app can use your radios, GPS and Bluetooth.

### Hackberry app (HackberryPi CM5)

On 64-bit Raspberry Pi OS, Debian or Kali, use the [HackberryPi installer](docs/HackberryPi.md).
It sets up the 720 × 720 layout, BlackBerry keyboard shortcuts and battery gauge.

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/hackberry.sh | bash
```

### uConsole app (ClockworkPi uConsole)

Use the [uConsole installer](docs/uConsole.md) for a CM4 or CM5 with a 64-bit Debian-based system.
The 1280 × 720 layout keeps controls alongside the main view.

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | bash
```

Both installers select [Handheld mode](docs/Handheld.md) automatically on a fresh install.
The app groups map redraws and limits image memory. You can change the mode in **Settings → Display**.

## Update

On Windows, open **Releases** in the sidebar. When a newer Windows ZIP is available, extract it and open the new executable.

Press **Update** at the bottom of the side bar, just above Quit. It turns gold when a new version is out, installs it
and opens the app again. Or close the app, open a terminal, paste this line and press Enter:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash
```

Your logs, keys, settings, plans and maps are kept. **About** in the side bar shows the version you have.

The full guide, updating and uninstalling are in the [install page of the wiki](docs/Install.md).

## What it does

Quartermaster Desktop runs the same engine as [Quartermaster](https://github.com/valleytechsolutions/Quartermaster) on
the CardputerZero and the Raspberry Pi: the same scanning, WiGLE logs, uploads, Recon, Drive Alerts and tones. On top
of it sits a desktop app.

- **[Wardrive](docs/Wardrive.md)**: your numbers on top, with 2.4, 5 and 6 GHz networks in their own colours; an
  OpenStreetMap map with your route as a heat line and a density heat map; and the live list underneath. Every access
  point and device is counted once.
- **[Maximum coverage](docs/Settings.md#scan-profile)**: one click for the most thorough scanning the hardware can do,
  so no access point is missed.
- **[Recon](docs/Recon-and-Foxhunt.md)**: a radar of the devices around you, placed where they most likely are and
  how far, with alerts and tones for cameras, trackers and devices following you, and a signal bar on each flagged
  device that climbs as you get closer. Its History tab charts every past session from the logs: what was found, when
  in the week, what keeps coming back and how close it came.
- **[What it detects](docs/Detections.md)**: Flock and other plate cameras (with or without Deep scan), Axon body
  cameras, trackers, drones, skimmers, Wi-Fi Pineapples, Flipper Zeros, Biscuits, Pwnagotchis, adult devices (off until you turn them on), deauth
  floods and evil twins, plus wireless IDS checks: networks that drop their security, spoofed copies of your own
  networks, Karma access points and malformed network names. All on from the start, each with a tone you choose:
  a crow for Flock, a siren for Axon, and thirteen more.
- **[Hardware and nodes](docs/Hardware-and-nodes.md)**: plug in any Wi-Fi adapter, Bluetooth dongle, GPS, RTL-SDR,
  LoRa radio or ESP32 board and it is used straight away. Add, pair and flash Quartermaster Nodes from the app.
- **[Foxhunt](docs/Recon-and-Foxhunt.md#foxhunt)**: walk or drive to one device, with a signal meter, warmer or
  colder, Geiger clicks and its likely place on the map.
- **[RTL-SDR](docs/RTL-SDR.md)**: everything an RTL-SDR stick does on one page, a tab for each: Aircraft, Radio,
  Spectrum (with a bug sweep), Sensors and the Stick itself. Receive only.
  - **[Aircraft](docs/Aircraft.md)**: a live map of the planes the stick hears, gliding along their tracks, with
    everything each one says, its route and photo, military aircraft marked with a star, and every plane saved for
    WDGWars and Wardrift, with a wardrive or without one.
  - **[Radio](docs/Listen.md)**: hear airband, weather radio, marine, family radios, ham and FM, scan, and record.
  - **[Spectrum](docs/RTL-SDR.md#spectrum)**: scan a band and see what is on the air, with the peaks held, a
    waterfall and the strongest signals listed. Tap one to hear it on Radio.
  - **[Sensors](docs/Sensors.md)**: tyre pressure sensors, weather stations, meters and remotes heard through
    rtl_433, and a **Car following you?** alert when a car's tyre sensors keep turning up along your route.
  - **[Stick](docs/RTL-SDR.md#stick)**: what each stick is doing, a check of the stick, its frequency error measured
    and corrected, the gain for aircraft and the bias tee.
- **[LoRa](docs/LoRa.md)**: plug in a Meshtastic or MeshCore radio, or a USB LoRa stick such as the Elecrow
  MeshStick or Glytch Mesh Mod, and every node it hears is mapped, listed and logged packet by packet, ready for
  WDGWars and Wardrift. Chat over the mesh on its channels or node to node with your own name and short name, add
  and share channels, and pick your region and preset. With a LoRaPipe radio, capture raw LoRa the way Kismet does:
  hop every Meshtastic and MeshCore channel of your region, decode with your keys, and save a PCAP for Wireshark.
- **[Plan a drive](docs/Plan-a-drive.md)**: draw the streets you mean to cover and see how much you have done, with
  WDGWars territory and White Rabbit targets over the map (also on the Wardrive map). Organize saved plans,
  recover a draft, compare routes and print a PDF itinerary.
- **[Analyze](docs/Analyze.md)**: after a drive, the route, security, most seen networks, vendors (OUI) and every
  alert on the map, from your logs or any WiGLE CSV, and a report to share.
- **[Sightings](docs/Sightings.md)**: every alert from every drive merged on one map, filtered by kind (Flock, Ring,
  ALPR, trackers and more), drive, time and what moves, and exported to Google Earth, GeoJSON or CSV.
- **[Offline maps](docs/Offline-maps.md)**: download the streets of your area in Settings and the maps work with no
  connection.
- **[Logs and uploads](docs/Logs-and-uploads.md)**: WigleWifi-1.6 CSV logs, uploaded to WiGLE, WDGWars and Wardrift
  with Quartermaster's own uploader, and exports to KML (Google Earth), GPX and GeoJSON.
- **[Import](docs/Logs-and-uploads.md#import-logs-from-other-devices)**: logs from your other devices and other
  wardrivers in every format WiGLE takes (WiGLE CSV, Kismet, NetStumbler, GPX, KML …, zipped or not) and Biscuit
  backups, into one library with individual drive reports and a shared Alerts map.
- **[Stats](docs/Stats.md)**: your own numbers, ranks and a month of growth on WiGLE, WDGWars and Wardrift, side by
  side.
- **[Themes](docs/Themes.md)**: Dark (the standard Quartermaster look), Light, BWM (black and red), WDGWars
  (cyberpunk blue and purple), Graphite, Tactical, Arctic and Night Drive, chosen in Settings. Maps, radar and charts
  follow the theme.
- It only listens. It never connects to the networks and devices it hears and sends them no commands: it scans the
  way a phone does when it lists what is nearby. The one exception is LoRa messaging: a message you write on the
  LoRa page goes out from your own radio.
- On Windows, WLAN AutoConfig handles Wi-Fi discovery.

## Screenshots

| | |
| --- | --- |
| ![Analyze](docs/screenshots/analyze.png) Analyze | ![Analyze map](docs/screenshots/analyze-map.png) Analyze map |
| ![Sightings](docs/screenshots/sightings.png) Sightings | ![A device on Sightings](docs/screenshots/sightings-detail.png) A device on Sightings |
| ![Recon](docs/screenshots/recon.png) Recon | ![Foxhunt](docs/screenshots/foxhunt.png) Foxhunt |
| ![Aircraft](docs/screenshots/aircraft.png) Aircraft | ![Plan a drive](docs/screenshots/plan.png) Plan a drive |
| ![Settings and offline maps](docs/screenshots/settings.png) Settings and offline maps | ![Drive summary](docs/screenshots/drive-summary.png) Drive summary |
| ![Hardware](docs/screenshots/hardware.png) Hardware | ![Nodes](docs/screenshots/nodes.png) Nodes |
| ![Stats](docs/screenshots/stats.png) Stats | ![Logs](docs/screenshots/logs.png) Logs |
| ![LoRa](docs/screenshots/lora.png) LoRa | ![Sensors](docs/screenshots/sensors.png) Sensors |
| ![Spectrum](docs/screenshots/spectrum.png) Spectrum | ![Stick](docs/screenshots/stick.png) RTL-SDR stick |
| ![Boot](docs/screenshots/boot.png) Start | |

## Runs on

Parrot OS, Kali, Debian 12 and 13 (trixie), Ubuntu 22.04 and later, Raspberry Pi OS, Armbian, Fedora 44 and later, Arch and Omarchy,
on x86-64 and 64-bit ARM. It is tuned for small screens from 8 inches up and for low-power CPUs such as the Intel N100: the maps, radar and
plane views are drawn without a browser engine.

On Windows x64, the app uses Native Wi-Fi, Bluetooth LE and COM ports. Deep scan and live RTL-SDR aircraft reception
are available on Linux. See the [Windows feature list](docs/Install.md#windows-10-and-11).

## The wiki

Everything else is in the [wiki](docs/Home.md): [getting started](docs/Getting-started.md),
[keyboard shortcuts](docs/Getting-started.md#keyboard), [troubleshooting](docs/Troubleshooting.md) and
[development](docs/Development.md).

## Roadmap

1. **Foundation** (done): Wardrive with map, heat line, heat map and live list; Recon radar; Settings; Logs; Uploads;
   Hardware.
2. **Find and follow** (done): device locations on the radar, Foxhunt, the Aircraft map, drive plans, Maximum coverage
   and offline maps.
3. **Nodes and hardware** (done): every dongle found as it is plugged in, and adding, pairing and flashing
   Quartermaster Nodes from the app.
4. **Your history**: every device across every drive in one database, a stats dashboard of your totals and best
   streets, and exclusion zones.
5. **Packages**: AppImage and .deb files on every GitHub release.

## Credits

Quartermaster Desktop is made by Valleytech Solutions. The engine is Quartermaster's, and so are its credits: Recon
and Drive Alerts build on SquachWatch-CYD (GPL-3.0), Dragon Detector (MIT), flock-you (MIT) and the other work listed
in [Quartermaster's credits](https://github.com/valleytechsolutions/Quartermaster#credits).
The wireless checks, the Sensors tab and the exports take their ideas from the Kismet wireless IDS; none of its code
is used. Sensors are decoded by [rtl_433](https://github.com/merbanan/rtl_433) (GPL-2.0), run as its own program.

Maps © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Offline map regions are cut from the
[Protomaps](https://protomaps.com) OpenStreetMap builds. If you use online maps a lot, point the app at your own tile
server with `QMDESK_TILES=https://your.server/{z}/{x}/{y}.png`, as the OpenStreetMap tile policy asks.

## License

GPL-3.0. See [LICENSE](LICENSE).
