# What it detects

Quartermaster Desktop uses the detections of the Quartermaster engine, and a new install watches for **all of them**.
**Settings > Watch for everything** turns them all back on if you narrowed them down.

## Flock cameras, every way there is

A Flock camera is listened for in every way at once, from the scans the wardrive already runs, so none of them takes
anything away from it:

- **Wi-Fi**: a camera's own setup network and Flock's own address block, in every scan of every adapter.
- **Bluetooth**: Flock's batteries, by name, by serial and by the Flock service, on every Bluetooth adapter.
- **Deep scan**: the probe requests Flock cameras send, heard on channels 1, 6 and 11 by a spare USB adapter in
  monitor mode. Auto takes an adapter you can spare; with **Monitor adapter** in Settings you pick one yourself.
- **A Dragon Detector on USB**, when one is plugged in: it hears the same probes on a radio of its own, during a
  wardrive, so no spare adapter is needed.

When one way cannot run here (no Bluetooth adapter, no spare adapter for Deep scan), the others still catch it.
**Settings > Scan profile** shows which ways are listening on this computer, and why one is not.

### With Deep scan off

An ordinary Wi-Fi scan hears access points only. It cannot hear the probes a camera sends, whatever software runs
it: that takes Deep scan or a Dragon Detector. What it does hear, and what alerts with Deep scan off:

| Heard | Graded | Why |
| --- | --- | --- |
| A network named `Flock-` and six characters that are the end of its own address, such as `Flock-7F68FF` on `70:C9:4E:7F:68:FF` | Medium. Strong in Flock Safety's own address block, `B4:1E:52` | The camera's setup network names itself after its address. In flock-you's field data 780 of 803 such networks do |
| The same kind of name that does **not** match its address (`Flock-123456`), or the bare name `Flock` | Weak, no alert | Imitations, placeholders, and the lure some tools send |
| An address in Flock Safety's own block, `B4:1E:52` | Medium | The only block registered to Flock |
| Bluetooth name `FS Ext Battery` from one of the ten address blocks those batteries are heard from | Medium | Name and block together. Either one alone stays weak |
| Bluetooth maker data of Xuntong (`0x09C8`) carrying a battery serial, `TN` and digits | Medium, with the serial shown | The serial is the second sign. The company number alone stays weak |
| Bluetooth name `Penguin-` and a ten digit serial that starts 20, 21, 30 or 31 | Medium | The newer battery's name |
| The Flock Bluetooth service | Strong | Flock's own 128-bit service |

A chip maker's address block alone never alerts: laptops and televisions use the same radios.

**What this finds, and what it does not.** These ways find a camera that is being set up, an older camera and the
batteries. The people who gathered the field data (flock-you) say that the cameras' setup network was switched off
around December 2025 and that the Bluetooth ways found fewer from spring 2026 on. So with Deep scan off, driving
past a current camera and hearing nothing is to be expected. The probes a camera sends are what gives a current one
away: turn **Deep scan** on with a spare adapter, or plug in a Dragon Detector. None of these rules has been tried
on a live camera yet; tell us what yours hears.

## Alert sounds

A **Flock camera caws like a crow**, an **Axon body camera sounds a siren** and an **ADULT DEVICE gets the Oo la la**,
while you wardrive and in Recon. These three sounds are made by the app itself, not recorded. Pick
another tone for any kind in **Settings > Drive Alerts**; Recon uses the same choice for these three kinds. A kind
whose tone is turned off there (unticked, set to Silent, or all alert tones off) makes no sound in a wardrive, and
in Recon gets the ordinary beep every other kind gets.

The crow and the siren are never held back: they sound from the very first second of a drive, right after any other
kind's tone, and with no limit an hour. One caw covers 30 seconds (cameras stand in pairs and rows at one crossing)
and one siren 20 seconds. Most other kinds wait out the first minute of a drive and share an hourly limit, so a busy
street of trackers stays quiet.

The tones to pick from, each with a ▶ button beside it to hear it: Siren, Yelp, Chirp, Shutter, Ping, Blip and Beep from
Quartermaster, the **Crow caw**, and fourteen more in the desktop app:

| Tone | What you hear |
| --- | --- |
| **AAAAAAAA** | One long shouted "ah" that cracks upward and trails off. About two and a half seconds |
| **Sonar** | A submarine's ping, and its echo coming back twice, fainter each time |
| **Klaxon** | Two blasts of a dive horn: ah-OO-gah |
| **Radar lock** | Beeps that come faster and faster, then one solid tone |
| **Laser** | Three shots of a ray gun: pew, pew, pew |
| **Owl** | Hoo, hoo-hoo, hooo. Soft and low, for a quiet car |
| **Arcade** | A quick run up the notes of an old arcade machine paying out |
| **Quest chime** | An 8-bit "you found something hidden" moment from an old adventure game: notes climbing with an echo, then a bright ring |
| **Pixel hop** | An 8-bit platform hero jumping up and landing on something good: a slide up, a thump, a happy bouncing arpeggio |
| **Robo charge** | An 8-bit robot powering up: a whirling arpeggio that climbs, a blast, and two quick ready blips |
| **High score** | Loud. An 80s arcade cabinet flashing a new high score: a square-wave run up two octaves, three hammered top notes over a snare, a held wobbling chord |
| **Warp alarm** | Loud. An 80s space shooter's "fleet incoming" warning: four diving square-wave whoops, each answered by a rising blip, over a throbbing bass |
| **Oo la la** | A sung, teasing "Ooh la la": a swooping "ooh", then "la" and a higher held "LAA". ADULT DEVICE's own sound |
| **Rangers** | Six quick, high communicator beeps. About a second and a half. A short recording, not made by the app |

The 8-bit jingles and the two 80s arcade sounds are written for this app in the style of an old games console's and
arcade cabinet's sound chips (pulse, triangle and noise voices). They are original tunes, not copies of any game's
music or sound effects. High score and Warp alarm are pushed into a soft limiter, as a cabinet's small amplifier
was, so they are much louder than the others at the same volume setting.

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
| ADULT DEVICE | Adult toys (Lovense, We-Vibe, Satisfyer and about thirty other makers) and broadcast toy remotes. **Off until you tick it.** See [ADULT DEVICE](#adult-device) below |
| Following you? | Any device seen again in several places along your route |

About the hacker hardware:

- **Pwnagotchi** is a strong match: its adverts carry its own fields.
- **Flipper Zero** is matched by its three Bluetooth services (one per case colour), a medium match when it also
  sends its name, and weakly by its name alone. Flipper Devices' company number, their `0C:FA:22` addresses and
  service `0x3080` are **not** a Flipper Zero: the BUSY Bar desk sign sends those.
- **Wi-Fi Pineapple** is matched by its name, its default network names and its address pattern. The **Pineapple
  Pager** has no signature of its own yet, so it shows up through the same address heuristic, as a weak match.
- **Biscuit** is matched by its Bluetooth service together with its name. Whether it is a Pro or another model
  cannot be told over the air.

## ADULT DEVICE

Adult toys that are switched on and not connected to their app say who they are to anyone listening. The **ADULT
DEVICE** kind lists them in Recon and alerts while you wardrive, with a sung **Oo la la** unless you pick another tone.
The alert comes up as **ADULT DEVICE**.

**It is off by default**, in Recon and in Drive Alerts. Turn it on by ticking **ADULT DEVICE** in **Settings > Alert
me about** (wardriving) and in Recon's list of kinds. **Watch for everything** does not switch it on, and does not
switch it off if you have. Updating from a version that had the old **18+** kind turns it off once and swaps its
scream for the Oo la la (a tone you picked yourself stays).

What it hears:

- **Lovense** and compatible toys: by the maker's own Bluetooth service (a strong match, and it still works when the
  owner has renamed the toy) or by a name that starts `LVS-` (medium). A `LOVE-` name counts only with the serial
  service those toys send beside it (medium). The model is shown when it can be told.
- **We-Vibe** and **Satisfyer** by their own control services, when the toy advertises them before it is connected
  (medium).
- **About thirty other makers** by their own product names, exactly as broadcast: Hismith, The Handy, OhMiBod,
  Kiiroo, LELO, Lovehoney, MysteryVibe, Vorze, Vibratissimo, ZALO, Je Joue, PicoBong, Magic Motion, Svakom and more.
- **A broadcast toy remote in use** (strong): the cheap "Love Spouse" style toys have no connection at all. The
  phone app, a remote or a hacking tool broadcasts each command and every toy in range obeys. Hearing that command
  means a toy nearby is being driven right now. The remote is what is found, not the toy.
- Left out on purpose, because they would flag things that are not toys: everyday words many gadgets use as a name
  (Sync, Nova, Wand, Pearl, Launch), a `LOVE-` name on its own, four-letter factory codes, chip makers' company
  numbers and the stock serial service half of all gadgets carry. So some toys are not found. None is guessed.

While you wardrive, one advert never alerts: a toy has to be heard twice. Recon lists it, and sounds, the first time
it hears it, as it does for every kind. The app never connects to a toy and never sends it anything: it reads what
the toy (or its remote) tells every scanner nearby.

Sources: the open protocol notes of the buttplug.io project, the adult mode of the Dragon Detector firmware, and the
command format written in the open Mayhem firmware's toy controller, used here only as a fact to listen for (Mayhem
sends it; Quartermaster only hears it). No code was copied from any of them.

## False alarms taken out

- **In-vehicle routers are not Axon.** Cradlepoint and Sierra Wireless routers ride in buses, ambulances and shop
  tills far more often than in patrol cars. They no longer show as a weak Axon hint.
- **"Axon" inside another word** (Jaxon's AirPods, Saxon, Klaxon) is not an Axon name.
- **The BUSY Bar is not a Flipper Zero**, as above.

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
Deep scan on, and **Maximum coverage** has one adapter in three listen for it once there are three, or one of two USB
adapters with 6 GHz.

It only listens. It never connects to the devices and networks it hears and sends them no commands: it scans the
way a phone does when it lists what is nearby.
