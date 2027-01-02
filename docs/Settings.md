# Settings

**Direct scans** (on in Maximum coverage) lets all Linux adapters [share the channels](Shared-USB-scanning.md) and
learns during the drive which ones are busy. **Adaptive wardriving** is for when that is off: it revisits popular
Wi-Fi channels learned from recent completed Quartermaster drives. It uses the radio helper for USB adapters and takes
effect on the next drive. Install or update the app with `install.sh` if the helper is missing.

With Direct scans and Deep scan both off, learning samples up to eight completed logs from the last seven days in a
cancellable background task. Reading is bounded to 16 MiB, 80,000 rows and 16,000 distinct frequency/device
pairs. Only frequency scores remain in the profile. Popular visits stay inside each adapter's assigned
channels. Full-share sweeps remain due after at most two popular visits or 15 seconds since the previous
full sweep completed. A slow driver can take longer to finish a request.

With only Deep scan enabled, the older independent adaptive path remains in use. It reuses a
local cache from up to 12 logs modified in the last 30 days, sampled to 4 MiB and 20,000 devices per log.
The first and every fourth sweep cover all channels. Other sweeps revisit up to six popular frequencies.
That path can overlap channels between adapters. The cache stores totals and file signatures without
network names, addresses or locations.

Windows chooses native Wi-Fi channels itself, so this setting is visible but disabled there. It does not change
node plans or Deep scan listening patterns. Channel popularity comes from recent history across all routes,
so it may be less useful when travelling to a new area. Full sweeps continue to discover quieter channels.

![Settings](screenshots/settings.png)

Settings combine the bundled Quartermaster engine with Desktop-specific controls. Upstream changes are ported
selectively; some choices and defaults differ from the CardputerZero and Pi interfaces. Cardputer-only power
and GPIO controls are not offered by Desktop.

While a wardrive runs, the scanning, Deep scan, logging and GPS settings are locked so the log stays consistent.

## Scan profile

A new install starts on **Maximum coverage** and **Watch for everything**, with alert sounds on, so the app scans as
hard as the hardware allows from the first drive.

**Use Maximum coverage** selects a thorough scanning profile within the hardware's capabilities. Reception still
depends on channel timing, signal strength and the environment:

- every adapter, on every band, with no pause between scans;
- the weakest signals kept (down to −100 dBm) and hidden networks logged;
- Bluetooth checked twice a second, random addresses included;
- all adapters sharing the channels, none on the same one as another (Linux, with the radio helper);
- Deep scan on, listening with one adapter in three, or with one of two USB adapters that have 6 GHz, and radio
  tuning;
- ADS-B on auto and the power guard on.

**Use defaults** puts back the settings Quartermaster ships with, which are lighter on battery.

**Scan with all** on Linux sets no adapter aside to listen: all of them scan. It turns Deep scan off, and with it
deauth flood and evil twin alerts. See [How the Wi-Fi channels are shared](Shared-USB-scanning.md).

**Meshtastic GPS** is an explicit choice under GPS for each detected serial port. It reads the connected node's
own GPS over USB. Enable the node's GPS and set its update interval to 5 seconds. A fix older than 10 seconds is
not used for logging, even if the node keeps returning it. See [Meshtastic GPS](Meshtastic-GPS.md) for setup,
port ownership and validation limits.

**Watch for everything** turns on every Recon kind and every Drive Alert, each with its alert sound. See
[What it detects](Detections.md).

**Keep the screen on** (on by default) stops the screensaver, screen blanking and sleep while the app is open, so a
drive is never cut short. It works with Plasma, GNOME, MATE, Xfce, Cinnamon and the system itself, and lets go when
you quit.

**Distance units**: Automatic uses miles where the roads do (the US, the UK and a few others, from the Wi-Fi country),
else kilometres. Or pick one.

**Side bar**: Wide gives big names beside the icons. Compact is slimmer, with smaller names beside the icons, or under
bigger icons on a portrait screen. Icons only gives the pages the most room (each name is in its tool tip). Automatic
is compact on screens under 1100 pixels wide, like an 8" laptop at 960x600, and wide on bigger ones. Drag the side
bar's right edge (in for icons only, out for the names; double-tap it to flip), or press Ctrl+B or the logo, at any
time: the choice is kept.

**Drive summary**: the card shown when a wardrive stops. See [Wardrive](Wardrive.md#when-the-drive-stops).

**WDGWars ground**: with the Wars layer on, a short note when you drive onto another team's ground, or back onto
your own when one of your cells is about to be lost. See [WDGWars on the map](Plan-a-drive.md#wdgwars-on-the-map).

The line under the profiles says whether the radio helper is ready, and the **Flock detection** line says which ways
of hearing a Flock camera can run on this computer (see [What it detects](Detections.md#flock-cameras-every-way-there-is)).
**API Keys** is the last card, at the very bottom. If it is not installed, run the installer again.

## Recording and GPS

**Logging > Record without GPS** controls what a drive keeps while no usable position is available:

| Choice | Result |
| --- | --- |
| **Off** (default) | Positioned recording waits for a usable GPS fix. |
| **Summary only** | Keep a local drive summary and observation counts during GPS outages. |
| **Summary + local rows** | Also save unlocated Wi-Fi/Bluetooth observations in a local `.nofix.csv` companion. |

Local observations appear in Logs as **Local Wi-Fi + BT** and can be inspected without map positions. These files
have no upload destinations. If GPS becomes usable during the same drive, positioned rows use the matching
drive basename and can be uploaded normally. The app does not interpolate coordinates for the unlocated rows.

**GPS source** selects a receiver explicitly or uses automatic discovery. For a Quectel LG290P, choose its named
profile and check **Hardware** for receiver and fix status. **RTK corrections > Configure** opens the optional
NTRIP settings; it stays disabled until configured. See [LG290P and RTK](LG290P-RTK.md).

## Display

![Screen rotation in Settings](screenshots/settings-display.png)

**Screen rotation** turns the whole screen: Landscape, Portrait right, Landscape flipped or Portrait left, or
**Automatic**, which follows a convertible's tilt sensor. **Leave it to the system** (the default) never touches the
screen. After a turn you pick by hand, a card asks whether to keep it and turns the screen back by itself after 15
seconds if nobody answers. See [Screen rotation](Screen-rotation.md).

**Finger scrolling**: every list, table and page scrolls under a finger, as on a tablet, glides on after a flick and
stops under a touch; a tap is a click. A finger on a map moves the map. If dragging with a finger still selects
instead of scrolling, your touch screen reaches Linux as a mouse: pick **Finger or mouse**.

**Handheld mode** groups map redraws, limits map image memory and reduces animation rates.
**Automatic** enables it on a HackberryPi CM5 or ClockworkPi uConsole. Select **On** or **Off** to override
detection on any computer. Use **Restart now** or reopen the app later to apply the change.
See [Handheld mode](Handheld.md) for the display and memory settings.

## Appearance

Eight themes (Dark, Light, BWM, WDGWars and four more), each shown as a small picture of the app in its colours.
Click one to choose it: it is saved straight away, and **Reopen now** brings the app back in it, on the Settings page,
in about two seconds. If a scan is running, the button says **Stop scan and reopen** (the log is saved first), or the
theme simply comes on the next time you open the app. **Keep** goes back to the theme in use. See
[Themes](Themes.md) for all eight.

## Network watch and sensors

- **My networks**: your own Wi-Fi networks, each as `Name = address, address`. The same name from any other address
  raises a **Spoofed network** alert. **Add the network I'm on** fills in the network this computer is connected to.
  An address may be cut short (`AA:BB:CC:DD`) to cover a mesh of one maker, and radios of the same router a few
  numbers apart count as yours.
- **Sensors**: **Auto** listens for sub-GHz sensors with every wardrive when an RTL-SDR stick is free. **Only when I
  press Listen** leaves it to the [Sensors](Sensors.md) tab of the RTL-SDR page.
- **Sensor frequencies**: Auto picks them from your country. See [Sensors](Sensors.md#listening).

## Offline maps

The map source, region downloads and the map engine (built in, or MapLibre as an optional install). See
[Offline maps](Offline-maps.md).

## API Keys

Last on the page: your WiGLE, WDGWars and Wardrift keys, which send finished logs and read your [Stats](Stats.md).
The upload chip in the top bar jumps straight here.

- A site with no key shows a box to paste it into (WiGLE takes the API name and token, or its *Encoded for use* text
  in the first box). **Save** lights up once the key is complete, and a new key is tested straight away.
- Once a key is saved the box goes away, so nothing can be typed over it by accident. The key shows only as its last
  four characters, with **Test key**, **Change** (paste a new one; **Cancel** keeps the old) and **Remove** (press it
  twice; the second press confirms).
- Each site's line shows what it has been sent, and **Upload now** sends everything waiting.

See [Logs and uploads](Logs-and-uploads.md#uploads).


## Custom alert sounds

In the alert-sound controls, **Open sound folder** opens this app's local `tones` folder. Add short WAV files,
then choose **Refresh sounds**. Up to 20 named sounds are offered; files are limited to 4 MB and playback to
six seconds. MP3 is available when `ffmpeg` is installed. Sound preparation runs in the background with bounded
work and cache storage. A missing or unreadable selection stays saved and falls back to Beep; the selector
labels missing files as unavailable. Hush and shutdown cancel queued preparation and playback.

## Remembered Wi-Fi names

A hidden network can show a previous name followed by **(remembered)** in Wardrive and Recon. History matches
an exact BSSID and keeps at most 20,000 names for 90 days. Actual observed names always take precedence.
Hints are display-only: they are not written as advertised SSIDs, uploaded or used as detection evidence.
The history is stored locally in `wifi-names.json` inside the application data folder.
