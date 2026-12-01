# What it detects

Quartermaster Desktop uses the detections of the Quartermaster engine, and a new install watches for **all of them**.
**Settings > Watch for everything** turns them all back on if you narrowed them down.

## Flock cameras, every way there is

A Flock camera is listened for in every way at once, from the scans the wardrive already runs, so none of them takes
anything away from it:

- **Wi-Fi**: Flock network names and the makers' addresses, in every scan of every adapter.
- **Bluetooth**: Flock's Bluetooth batteries (Penguin) and the Flock service, on every Bluetooth adapter.
- **Deep scan**: the probe requests Flock cameras send, heard on channels 1, 6 and 11 by a spare USB adapter in
  monitor mode. It needs an adapter you can spare; the ones that keep a band (6 GHz) for the wardrive are never taken.

When one way cannot run here (no Bluetooth adapter, no spare adapter for Deep scan), the others still catch it.
**Settings > Scan profile** shows which ways are listening on this computer, and why one is not.

## Alert sounds

A **Flock camera caws like a crow** and an **Axon body camera sounds a siren**, while you wardrive and in Recon. The
crow is made by the app itself (no recording is shipped). Pick another tone for any kind in **Settings > Drive
Alerts**; Recon uses the same choice for these two kinds. A tone turned off stays off.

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
| Security dropped | An access point that was protected (WPA2, WPA3 or Enterprise) now offers the same network open, with WEP or with old WPA. Heard both ways by turns, it is likely a copy of the access point | Any Wi-Fi adapter |
| Spoofed network | One of [your own networks](Settings.md#network-watch-and-sensors) by name, from an address that is not one of your access points | Any Wi-Fi adapter |
| Karma AP | One access point answering to four or more network names within 10 minutes, as Karma and MANA rogue access points do to catch phones | Any Wi-Fi adapter. Deep scan catches more |
| Malformed network name | A network name with control characters, format strings (`%n`, or several such as `%s%x`) or script, made to break or take over whatever shows it | Any Wi-Fi adapter |
| Car following you? | A car's tyre sensors heard in four places over 2 km apart for at least 10 minutes. See [Sensors](Sensors.md) | An RTL-SDR stick and rtl_433 |

The last five are the desktop app's own wireless checks, in the spirit of the alerts of the Kismet wireless IDS. Each
one is raised once, then stays quiet for at least half an hour. They are on from the start, and an update turns them
on without changing the kinds you chose.

The [Hardware](Hardware-and-nodes.md) page shows which adapter can listen. [Settings](Settings.md#scan-profile) turns
Deep scan on, and **Maximum coverage** uses every spare adapter for it.

It only listens. It never sends anything to the devices and networks it hears.
