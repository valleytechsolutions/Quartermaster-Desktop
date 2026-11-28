# What it detects

Quartermaster Desktop uses the detections of the Quartermaster engine, and a new install watches for **all of them**.
**Settings > Watch for everything** turns them all back on if you narrowed them down.

Every alert says how sure it is. A **strong** match is a signature that is hard to fake. A **weak** match is a name or
an address pattern, which anyone can copy, so treat it as a hint.

## Devices (Recon and Drive Alerts)

| Detection | What it is |
| --- | --- |
| Flock camera | Flock Safety licence plate cameras |
| ALPR | Other licence plate readers |
| Raven sensor | Flock's gunshot listening sensors |
| Axon body camera | Axon body cameras and TASER gear. The Axon Bluetooth signature is a strong match |
| Camera | Dashcams and other cameras with a setup hotspot |
| Ring camera | Ring doorbells and cameras |
| Meta glasses | Ray-Ban Meta and other camera glasses |
| Card skimmer | Serial Bluetooth modules of the kind used in skimmers. They are common and usually harmless, so it is a weak match |
| Drone | Drones broadcasting Remote ID, decoded with their position. A strong match |
| AirTag | Apple AirTags and Find My trackers |
| Samsung tag, Google tag, Tile | The other trackers |
| Hacker hardware | Wi-Fi Pineapple, Pwnagotchi, Flipper Zero, Biscuit, Nyanbox, Halehound and Fox |
| Proximity beacon | iBeacons in shops and venues. Quartermaster leaves it off because they are everywhere |
| Smart speaker | Smart speakers and their setup hotspots. Quartermaster leaves it off for the same reason |
| Following you? | Any device seen again in several places along your route |

About the hacker hardware:

- **Pwnagotchi** is a strong match: its adverts carry its own fields.
- **Flipper Zero** is matched by its Bluetooth company id and by its name.
- **Wi-Fi Pineapple** is matched by its name, its default network names and its address pattern. The **Pineapple
  Pager** has no signature of its own yet, so it shows up through the same address heuristic, as a weak match.
- **Biscuit** is matched by its Bluetooth service. Whether it is a Pro or another model cannot be told over the air.

## Attacks (Drive Alerts)

| Detection | What it is | Needs |
| --- | --- | --- |
| Deauth flood | Someone knocking devices off a network | **Deep scan** with a spare USB Wi-Fi adapter that can listen (monitor mode), or a Dragon Detector |
| Evil twin AP | The same network name open on one access point and protected on another nearby | Any Wi-Fi adapter. Deep scan catches more |
| Burst of fake adverts | Floods of made-up Bluetooth adverts, as Flipper and similar tools send | Bluetooth |
| LoRaWAN network | Smart meters and other LoRaWAN networks, one alert per operator | A LoRa radio |
| My alert | Any address or name you add yourself | Any |

The [Hardware](Hardware-and-nodes.md) page shows which adapter can listen. [Settings](Settings.md#scan-profile) turns
Deep scan on, and **Maximum coverage** uses every spare adapter for it.

It only listens. It never sends anything to the devices and networks it hears.
