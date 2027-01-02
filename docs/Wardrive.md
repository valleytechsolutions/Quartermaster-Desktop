# Wardrive

![Wardrive with synthetic demo data](media/wardrive-tour.png)

Press **Start wardrive** and every Wi-Fi network and Bluetooth device you pass is logged in WiGLE format with where
you heard it.

Press **Start wardrive** (or **F5**) to begin and again to stop. **Discard**, next to Stop while a drive runs, stops
without saving: after you confirm, that drive's log, aircraft, mesh and alert files are deleted and nothing is
uploaded. Earlier logs are never touched.

## The numbers

- **Wi-Fi networks**: the total in gold, then **2.4 GHz** (green), **5 GHz** (blue) and **6 GHz** (pink), with a bar
  of how they split and how many rows are logged. Networks that share a name but not an address are counted apart;
  the same address heard on many channels is counted once.
- **Bluetooth**: LE and classic devices, and how many times all devices were heard.
- **Last minute**: new networks and devices found in the last minute, with a line of the last ten minutes and the
  best minute of the drive. It shows at a glance whether a street is worth it.
- **Open Wi-Fi**: open and WEP networks, and their share of all Wi-Fi.
- **Alerts**: Drive Alerts on this drive, red once there is one.
- **Drive**: time on the drive, distance and your speed. Miles or kilometres follow the Wi-Fi country, or
  Settings > Distance units.

## The channel analyzer

![Channel analyzer with synthetic demo data](screenshots/band-lanes.png)

Under the numbers, while a drive runs, every Wi-Fi channel is a bar, with 2.4, 5 and 6 GHz side by side in their own
colours:

- **The light** behind the bars is where each adapter listens now, with the adapter's name under it. It moves from
  channel to channel and takes the colour of the band it is on. Small white feet mark all the channels of its turn.
  Inside a turn its place is worked out from the adapter's usual pace.
- **A bar lights up** when its channel is visited and fades until the next visit, so a channel being missed goes dark.
- **The taller the bar**, the more networks were heard there in the last half minute. A thin line shows where it
  stood before it fell.
- **Beside each band** is how many networks are near, how many channels it has and how soon each one comes round.
- **The chips** underneath say what every adapter and Bluetooth are doing.

Click it to make it a thin strip, and click again to bring it back. Small screens start with a smaller one, so the map
keeps its room. Hover over a bar for its channel number, frequency and last visit. A band none of your adapters can use
says so.

Windows picks the channels itself and does not say where it is. There the bars light up when something was heard on
them, and no light moves behind them. On a screen or window 480 pixels low or wide the analyzer is on the full-screen
map only.

## On a small screen

On a small screen the names end in … and the numbers shrink a little rather than being cut off.

If storage cannot save older observations, a **Recording paused** notice explains the problem. Restore free
space or write access; recording retries and resumes after a durable save. A warning after stopping directs you
to Logs if some data could not be finalized. Final visit counts are reconciled after all recording parts finish;
live and checkpoint counts remain provisional. See [recording recovery](Logs-and-uploads.md#recording-recovery-and-visit-counts).
During a slow save, live rows and counters can briefly retain their previous values while the interface remains
usable. Map refreshes resume after the recording transaction releases its data.

A hidden network may show a name followed by **(remembered)**. This is a local display hint for the same BSSID,
not a name advertised in the current observation. It is excluded from detection evidence and upload fields.

## The map

| Button | |
| --- | --- |
| Follow | Keep the map on you (**F**), on by default. The arrow glides smoothly from fix to fix and the map moves with it, with you a little behind the middle so more of the road ahead is in view. Dragging the map turns Follow off for a look around: a gold **◎ Follow me** button shows how long until the map comes back to you by itself (15 seconds after your last touch), or tap it to come back now. Turning Follow off with its button keeps it off. |
| Heat | Where you found the most, as a glow. |
| Line | The route you drove, coloured from blue (little found) to red (a lot). |
| Dots | A dot for every network and device, in its band colour. Wi-Fi dots are larger. Where a network was heard from several places, its dot is put where it most likely is. |
| Plan | The drive you planned on the [Plan](Plan-a-drive.md) page, with how much of it you have covered. |
| Wars | WDGWars over the map: every team's cells in its own colour with a key in the corner (tap a cell for who holds it), your own cells that are wearing off, the White Rabbit targets and your team and rank. Kept for use with no internet. Needs your WDGWars API key. See [WDGWars on the map](Plan-a-drive.md#wdgwars-on-the-map). |
| Pin | Pin where you are (**P**). Tap a pin for its time and distance; tap that note to remove it. See [Pins](Plan-a-drive.md#pins). |
| ⤢ | Full-screen map (**M**): the map fills the screen and the numbers (Wi-Fi by band, Bluetooth, the last minute, open Wi-Fi, alerts, the drive) stay on top of it. **Exit**, **M** or **Esc** brings the side bar, the header and the list back. |

Drag to move the map, and zoom with the wheel, **+** and **−**, a double-click or a double tap. On a touch screen,
pinch with two fingers: the place between them stays between them, so one pinch zooms and moves the map at once.
When the fingers lift, the map settles on the nearest zoom level, where it is sharpest. A touchpad pinch works too
where the desktop passes it on (Wayland). While **Follow** is on, a pinch zooms about you and keeps following.

The bar with the small handle between the map and the live list is a grip: drag it down for a bigger map and a
shorter list, or up for the opposite. It works with a finger too. The split is kept as a share of the height, so it
looks the same after the screen turns and the next time the app opens. Double-click the grip to go back to the usual
split.

Bottom left, the map shows how many networks each band has, Bluetooth, and your speed, heading and position (on a short
map, such as an 8" laptop's, this readout steps aside so the road stays clear: the same numbers are on the cards
above). Top left, a green line says how many Wi-Fi radios are scanning, how many channels they share (on Windows, how
long each sweep takes), and that Bluetooth is on. If a radio cannot scan, it turns amber and names each adapter with the fix. A Wi-Fi adapter whose sweep has not
finished for 25 seconds, or a Bluetooth adapter that stopped discovering, is said there too, so a gap never goes
unnoticed.

## Everything else you plug in

Plug in more radios and they join the drive, each with a bar on the map beside the radio line. A bar shows only
while its radio is plugged in.

**Aircraft.** With an RTL-SDR stick, every plane it hears flies across the map, pointing where it is going, in the
colour of what it is (see [Plane colours](Aircraft.md#plane-colours)), with a trail of where it flew. Each one is labelled with who it is: its callsign and
airline (UAL1234 United), how it flies (altitude, speed) and what it is (airliner, heavy jet, light aircraft,
helicopter, drone and the like, from what the plane itself sends). A plane beyond the edge of the map is marked at
the edge, pointing its way, with its name and distance, the nearest few first. The **AIRCRAFT** bar says how many are
around now (heard in the last minute) and how many this drive has logged, and names the nearest. The planes move
smoothly between positions. A plane squawking 7500, 7600 or 7700 turns the bar red, is circled in red and is
announced once.

Tap a plane for everything about it: callsign, airline, kind, its US registration (worked out from its address, with
no internet), the country it is registered in, altitude, speed, heading, climb, how far, its address and squawk.
Tap the map elsewhere, or the note, to close it.

The same stick does both: the wardrive logs every aircraft for WDGWars and Wardrift as before, and the map reads what
that receiver hears, so nothing extra runs.

**LoRa.** With a Meshtastic or MeshCore radio, every node it hears is drawn where it says it is (or, dashed, where it
was heard best), with a ring each time a packet comes in. The **LORA** bar says how many nodes were heard in the last
ten minutes, how many in all, how many packets this drive has logged, and the last one heard with its signal.

Tap a bar to choose what the map shows (the planes, their trails, the LoRa nodes), to fit the map to the planes for
a look around (it comes back to you by itself), or to open the Aircraft tab or the LoRa page. Your choice is
remembered.

The map uses OpenStreetMap. With [offline maps](Offline-maps.md) it works with no connection.

## The live list

Every network and device, newest first, with its type, name, address, maker, channel, band, security, signal bars,
best signal, how many times it was seen and when. A device found in the last 20 seconds is shown in gold.

- **Wi-Fi + BLE**, **Wi-Fi** and **Bluetooth** pick what is listed; **Open only** keeps open and WEP networks.
- The filter box (**Ctrl+F**) finds names, addresses and makers.
- Click a column to sort. Right-click the header to choose the columns. On a narrow screen the least useful columns
  step aside by themselves, so the list never scrolls sideways.
- Click a row to see where it was heard best. A strip under the list then says whether you heard it before this drive,
  when and how far from here. **☆ Bookmark** keeps it for later and **History** opens every time it was heard. See
  [Bookmarks](Bookmarks.md).
- Right-click a row to show it on the map, **Foxhunt** it, bookmark it, or copy its address, name or the whole row.

The maker comes from the IEEE list on your system (Wireshark, nmap or arp-scan install one), or from the one the
Analyze page can download.

## When the drive stops

A summary card shows what the drive found: Wi-Fi by band, Bluetooth, open Wi-Fi, alerts, time, distance and average
speed, the best minute and the rows logged. From there, **Analyze this drive**, **Upload now** or open **Logs**. Untick
**Show after every drive** (or Settings > Drive summary) to skip it.

## Alerts

Drive Alerts work as on Quartermaster: devices on your watch list, cameras and trackers, with the same tones. An
alert shows as a banner across the top of every page, with **Hide** and **Quiet 10 min**.

An Axon body camera always sounds a siren, two slow wails and a quick yelp like a patrol car, from the first second
of the drive and every time one is alerted (at most once every 20 seconds, so a patrol car going by is one siren).
Recon plays the same siren for an Axon. Choose another sound, or Silent, in Settings if you want it quieter.

## Scanning without a pause

Every Wi-Fi adapter starts its next sweep the moment the last one ends, on every band, and Bluetooth discovery runs
on every Bluetooth adapter at once without stopping: a long-range USB dongle as well as the laptop's own, including
one plugged in during the drive. If discovery stops (the adapter was switched off and on, the laptop woke from sleep,
the Bluetooth service restarted) it is started again within five seconds. The first Bluetooth adapter listens for Low
Energy without a break; with two or more, the others also listen for classic Bluetooth. A device heard by two adapters
is counted once, at its strongest. Updating to this version puts these scan settings back to the maximum once, in
case they were changed.
