# Wardrive

![Wardrive](screenshots/wardrive.png)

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

On a small screen the names end in … and the numbers shrink a little rather than being cut off.

## The map

| Button | |
| --- | --- |
| Follow | Keep the map on you (**F**), on by default. The arrow glides smoothly from fix to fix and the map moves with it, with you a little behind the middle so more of the road ahead is in view. Dragging the map turns Follow off for a look around: a gold **◎ Follow me** button shows how long until the map comes back to you by itself (15 seconds after your last touch), or tap it to come back now. Turning Follow off with its button keeps it off. |
| Heat | Where you found the most, as a glow. |
| Line | The route you drove, coloured from blue (little found) to red (a lot). |
| Dots | A dot for every network and device, in its band colour. Wi-Fi dots are larger. Where a network was heard from several places, its dot is put where it most likely is. |
| Plan | The drive you planned on the [Plan](Plan-a-drive.md) page, with how much of it you have covered. |
| ⤢ | Full-screen map (**M**): the map fills the screen and the numbers (Wi-Fi by band, Bluetooth, the last minute, open Wi-Fi, alerts, the drive) stay on top of it. **Exit**, **M** or **Esc** brings the side bar, the header and the list back. |

Drag to move the map, and zoom with the wheel, **+** and **−**, a double-click or a double tap. On a touch screen,
pinch with two fingers: the place between them stays between them, so one pinch zooms and moves the map at once.
When the fingers lift, the map settles on the nearest zoom level, where it is sharpest. A touchpad pinch works too
where the desktop passes it on (Wayland). While **Follow** is on, a pinch zooms about you and keeps following.

The bar with the small handle between the map and the live list is a grip: drag it down for a bigger map and a
shorter list, or up for the opposite. It works with a finger too. The split is kept as a share of the height, so it
looks the same after the screen turns and the next time the app opens. Double-click the grip to go back to the usual
split.

Bottom left, the map shows how many networks each band has, Bluetooth, and your speed, heading and position. Top left,
a green line says how many radios are scanning; if one cannot, it turns amber and names each adapter with the fix.

The map uses OpenStreetMap. With [offline maps](Offline-maps.md) it works with no connection.

## The live list

Every network and device, newest first, with its type, name, address, maker, channel, band, security, signal bars,
best signal, how many times it was seen and when. A device found in the last 20 seconds is shown in gold.

- **Wi-Fi + BLE**, **Wi-Fi** and **Bluetooth** pick what is listed; **Open only** keeps open and WEP networks.
- The filter box (**Ctrl+F**) finds names, addresses and makers.
- Click a column to sort. Right-click the header to choose the columns. On a narrow screen the least useful columns
  step aside by themselves, so the list never scrolls sideways.
- Click a row to see where it was heard best. Right-click it to show it on the map, **Foxhunt** it, or copy its
  address, name or the whole row.

The maker comes from the IEEE list on your system (Wireshark, nmap or arp-scan install one), or from the one the
Analyze page can download.

## When the drive stops

A summary card shows what the drive found: Wi-Fi by band, Bluetooth, open Wi-Fi, alerts, time, distance and average
speed, the best minute and the rows logged. From there, **Analyze this drive**, **Upload now** or open **Logs**. Untick
**Show after every drive** (or Settings > Drive summary) to skip it.

## Alerts

Drive Alerts work as on Quartermaster: devices on your watch list, cameras and trackers, with the same tones. An
alert shows as a banner across the top of every page, with **Hide** and **Quiet 10 min**.
