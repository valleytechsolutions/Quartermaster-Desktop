# Sightings

![Sightings](screenshots/sightings.png)

Sightings puts every alert and detection from every drive you have ever logged on one map. A Flock camera you pass on
the way to work is in each of those drives' logs; here it is one pin, with how many drives you heard it on, every place
you heard it from, and when. Use it to see where the cameras, ALPR readers, Ring doorbells, skimmers and trackers in
your area are, and which ones you pass again and again.

It only reads your logs. Nothing is sent anywhere.

## Where it comes from

- **Drive Alerts and Recon logs** (`recon/drive_*.jsonl` and `recon/recon_*.jsonl` in the data folder): every alert
  and detection, with where you were when it was heard.
- **WiGLE logs** (`logs/quartermaster_*.wigle.csv`, plain or gzipped): the Recon signatures are run over every
  network and device in them, so a camera that never made it into a live alert is still found.

Logs of the same drive (the live log and the WiGLE log) count as one drive. A device is the same device on every drive
when it has the same address, so a camera with a fixed address lines up across months of drives, while a tracker that
changes its address shows once per address.

What each log gave is kept in `cache/sightings.json`, so the page opens fast however many drives you have. Only new or
changed logs are read again. While the page is open it checks for new logs every 30 seconds; **Rescan logs** reads
them now.

## Past alerts stay

Your alerts stay on the map even after their logs are gone. When you delete a log on the [Logs](Logs-and-uploads.md)
page, or remove one by hand, what it gave moves into `sightings/history.json` in the data folder, so the Flock camera
you found last spring is still there. The drive shows in the list with **(log deleted, kept here)**.

Only two things take a device off the map:

- **Discard** at the end of a wardrive throws that drive away, and its alerts with it.
- **Hide** on a device, for a neighbour's doorbell you pass every day. The **Hidden** filter lists what you hid;
  pick one and press **Show again** to put it back.

## Filters

| Filter | What it does |
| --- | --- |
| **Search** | A name, an address (with or without colons), a vendor or the evidence (for example `remote id`). Ctrl+F jumps here. |
| **Time** | All time, or the last day, week, month, three months or year. |
| **Drive** | Every drive, or one drive. With one drive, each device shows only what was heard on it. |
| **Fixed and moving** | **Stays put**: cameras, skimmers, sensors. **Moves**: tags, drones, body cameras, anything heard far apart or travelling with you. |
| **Alerted only** | Only what raised an alert on a drive, not everything a signature matched. |
| **2+ drives** | Only what you heard on more than one drive: the things you keep passing. |
| **New** | Only what was first heard on your latest drive. Those rows carry a green **NEW** badge. Shown once you have two or more drives. |
| **Hidden** | The devices you hid, and how many. Shown only when there are some. |
| **Kind chips** | One chip per kind found, in its own colour, with how many pass the other filters. With every kind on, clicking a chip shows that kind alone (for example only Ring cameras). Click more chips to add them; **All** brings every kind back. |

The map fits itself to what the filters leave.

## The map

- One pin for each device that stays put, at the signal-weighted middle of where it was heard. Solid pins raised an
  alert; faded ones were detected only.
- One pin for each place a moving device was heard from, with a small ring in the pin.
- Pins that would overlap are grouped with a count. Click a group to come closer.
- Hover a pin to see what it is, how many drives you heard it on and when you last passed it; over a group, what
  kinds are in it.
- Pinch, scroll or drag to move around. The map stays smooth with thousands of pins.
- **⤢** shows every pin (or press F). **◍** turns on a heat map of where you pass the most of them.
- Under the pins, each drive you have logged is a thin line: the streets you covered. **⟿** turns them off. Picking a
  device lights the drives it was heard on; picking one drive in the drive filter lights that drive.

## A device

Click a pin or a row for its details:

- **What it is**, in plain words: what a Flock camera or a Raven sensor does, what a tracker heard along your route
  may mean.
- Why it was flagged (the evidence), whether it alerted, how many drives and times it was heard, its best signal, and
  first and last heard.
- **Places it was heard**: each place, most heard first, with how many times, on how many drives and the best
  signal there. Click one to see it up close.
- **Drives it was on**: click a drive to light it on the map and mark where it was first heard on it, with the time.
  **Analyze ›** opens that whole drive on the [Analyze](Analyze.md) page.

The map shows each place it was heard from, joined to where it most likely is, or its trail when it moves.
**Copy address** copies the MAC, **Copy location** copies where it is, and **Hide** takes it off the map. Escape goes
back to the list.

The list sorts by most drives, last heard, most logged, kind or name.

## Export

**Export** saves the devices that pass the filters to the `reports/` folder of the data folder as:

- **KML** for Google Earth, one folder per kind, each pin coloured by kind.
- **GeoJSON** for QGIS, uMap or geojson.io, with the trail of each moving device.
- **CSV** for a spreadsheet.

## Small and turned screens

On a wide screen the list is beside the map. On a narrow or tall one (a laptop screen turned on its side) the list
goes under the map, and the filters wrap onto as many rows as they need. Nothing scrolls sideways.

![A device on the Sightings page](screenshots/sightings-detail.png)
