# Logs and uploads

## Logs

![Logs](screenshots/logs.png)

Everything a wardrive records goes to `~/quartermaster/logs`, one set of files per drive, all with the same name:

| File | What is in it |
|---|---|
| `….wigle.csv` | Wi-Fi, Bluetooth and cell towers, in **WigleWifi-1.6 CSV**, the format WiGLE, WDGWars and Wardrift take |
| `….aircraft.json.gz` | Every aircraft heard over ADS-B (with an RTL-SDR plugged in) |
| `….mesh.json.gz` | Every Meshtastic and MeshCore node heard over LoRa |
| `….lora.jsonl` | Every LoRa packet heard by a USB LoRa radio (never the text of a message) |

The Logs page lists them with their kind, size, when they were saved, and whether WiGLE, WDGWars and Wardrift have
each taken them.

### Aircraft and LoRa have their own tabs

The tabs at the top split the library: **All logs**, **Wardrives**, **Aircraft** and **LoRa**, each with its number of
logs.

Listening saves logs too, without a wardrive. The RTL-SDR tab saves the aircraft it hears when you stop and every hour.
LoRa saves its nodes every hour, when it ends and with **Save now** on the LoRa page. Each listen is its own log and
uploads to WDGWars and Wardrift like any other.

In **Aircraft** and **LoRa** each row says when the log was started, how many aircraft or nodes it holds and how many of
those can be put on a map, whether it comes from listening or from a wardrive, for how long it ran, and where it was
uploaded. The nodes and the packets of one listen are one row, so deleting it removes both. **Upload all** sends only the
logs of the tab you are on. Opening a log goes straight to its aircraft or its nodes.

### Find a saved recording

Use **Find a log by date, filename or device…** to search the library. It matches
filenames, saved dates, radio kind and available imported drive/device metadata;
all entered words must match. For example, combine a date with `biscuit` to find
an imported drive. **Ctrl+F** focuses the field. **Enter** selects and focuses
the first matching log; open it with **Open** or choose **Device history** to
cross-reference its Wi-Fi/Bluetooth signals with the rest of the archive.

The count shows matching logs against the complete saved library, after applying
both the search and **Show** scope. Clear the
search or switch **Show** back to **All logs** when a recording is hidden by a
filter. Filtering does not rename, move, upload or delete any recording.

![Search saved recordings before opening local device history](screenshots/logs-history-search.png)

*Fictional recordings; the same search works with locally imported Biscuit logs.*

- **Open** (or double-click, or Enter) opens a log in the log analyzer, below. The other files of the same drive
  come with it.
- Pick several logs with Ctrl or Shift and press **Open … merged** to see them as one: the same network, aircraft or
  node heard on several drives is one row, with every log it was in.
- **Upload** sends the picked logs now (see [Upload from the Logs page](#upload-from-the-logs-page)).
- **Drive report** opens one Wi-Fi log on the [Analyze](Analyze.md) page. Select a single log for this action.
- **Device history** lists all recorded Wi-Fi/Bluetooth identifiers in one log, then expands a selected
  identifier across the local archive. It is also available from rows inside Logs and Analyze. See
  [Device History](Device-History.md) for time/place filters, source verification and evidence limits.
- **Delete…** (or the Delete key) removes the picked logs, after asking. It says when a log has not been uploaded
  everywhere yet. The log being recorded can't be deleted. Alerts found in a deleted log stay on the
  [Sightings](Sightings.md#past-alerts-stay) map.
- Right-click a log for the same, and to copy its path.
- **Import…** brings in logs from your other devices and other wardrivers (see below).
- On a portrait screen, **Drive report**, **Export**, **Import**, **Show** and **Open folder** are under **More**.
  On a small landscape screen (800×480), **Show** and **Open folder** are.

The list draws cells on demand, so a large library can scroll without building a separate item for every
cell. With 256 or more files, opening Logs also checks file headers in the background. The list checks
each folder once per refresh and reuses the header and row checks for up to 4,096 unchanged
files. Recording, newly added, replaced and deleted files are checked on the next refresh. The list, upload bar
and header use the same results. Sending still checks the files independently.

## Local observations without GPS

Enable **Settings > Logging > Record without GPS** to keep an optional local summary, or a summary plus
unlocated Wi-Fi/Bluetooth rows. Local-only drives appear as **Local Wi-Fi + BT**. Open them in the device tables;
their missing positions stay absent from maps. Active recordings cannot be deleted.

| Companion file | Purpose |
| --- | --- |
| `.summary.csv` | Local per-device summary, including unlocated observation counts. |
| `.nofix.csv` / `.nofix-N.csv` | Optional local rows recorded without usable coordinates. |

These companions have **no upload destinations**, including when selected explicitly. A real fix acquired during
the same drive starts the normal positioned WiGLE recording with the same basename. Local observations are not
retroactively assigned coordinates. See [Recording and GPS settings](Settings.md#recording-and-gps).

## Import logs from other devices

**Import…** (on a portrait screen, under **More**) brings wardrive logs made somewhere else into your own log
library: your phone, an ESP32 wardriver, a Biscuit, Kismet on another laptop, or another wardriver's logs. Pick log
files or archives, or **a whole folder** (an SD card, a backup folder): every log in it is found, archives inside
archives too. A bar over the list shows how far it is; **Stop** stops it, and nothing half-read is kept.

You can also **drag and drop** files or folders onto the drop area below **Import…**,
or anywhere over the Logs list. This accepts the same formats as the picker,
including Biscuit Manager `.biscuitbackup` files and shared ZIP backups. Dropping
copies recordings into the local library; the originals stay in place. Import
progress, **Stop**, duplicate detection and local Device History work the same
way as they do with the Import menu. Wait for an import to finish before dropping
another batch. For a large collection, drop its folder. Website links and remote
file-share URLs are not accepted.

Imported Wi-Fi and Bluetooth observations remain available when their source
omits GPS coordinates or timestamps. Missing fields stay blank: those records
can appear in Logs and Device History, but a record without coordinates cannot
appear on a map, and one without a timestamp cannot match a date filter. Large
Biscuit backups stage one finished drive at a time and use disk-backed unique
device counts when needed. Stopping before the backup finishes leaves none of
that partially imported backup in the library.

What it reads, plain or inside `.zip`, `.gz`, `.bz2`, `.xz`, `.tar` and `.tar.gz`:

| From | Files |
|---|---|
| WiGLE WiFi Wardriving and every WiGLE-format logger (phones, ESP32 wardrivers, the CardputerZero, Kismet's wiglecsv) | WiGLE CSV, any version |
| Kismet | `.kismet` (its SQLite log), `.netxml` with its `.gpsxml`, `.nettxt`, and the old semicolon `.csv` |
| NetStumbler | `.ns1` and the wi-scan text export |
| inSSIDer, WiFiFoFum, G-Mon and other mapping apps | GPX and KML waypoints that carry a MAC address |
| Apple | `consolidated.db` (WifiLocation) |
| Biscuit (the Biscuit Manager phone app) | the `.biscuitbackup` backup file, or the `.zip` the app shares: **every drive becomes one log**, named after when it started, with its name, its Biscuit and its counts |
| Anything else | CSV, TSV, JSON or JSONL logs with a MAC address, matched by their column names (BSSID, SSID, RSSI, Lat, Lon …); available timestamps and coordinates are retained |

JSONL imports stream one record at a time and accept UTF-8 or UTF-16 text. Each
line is limited to 1,048,576 characters. Nested JSON documents require a complete
parse and are limited to 64 MiB of input; use JSONL or CSV for larger collections.

Each one is saved as a WigleWifi-1.6 log in `~/quartermaster/logs/imported/`, your local database of everything
you ever wardrove: the log analyzer, **Drive report**, **Export**, [Analyze](Analyze.md) (one drive at a time),
Analyze's **Alerts** map and [Sightings](Sightings.md) read it like one of your own drives.

- Imported logs show **Imported** in the Kind column; hold the pointer over it for where the log came from (the
  device, the drive's name, the original file and what is in it). **Show** (beside Import; under More on a small
  screen) lists all logs, only this computer's, or only imported ones.
- Importing the same file again does nothing. A newer Biscuit backup brings only the drives that are not here yet.
  Delete an imported log and its file can be imported again.
- Imported logs are **never uploaded**, to WiGLE or any other site: the device that made them most likely did
  already (Biscuit Manager does), and the same drive twice would count twice. The same goes for a WiGLE log copied
  into the logs folder by hand from another device: only logs whose first line says *Quartermaster Desktop* are
  uploaded, and the others show **—** with the reason in each site's cell.
- Only wardrive data is read. A Biscuit backup also holds the app's saved Wi-Fi passwords and WiGLE, WDGWars and
  Wardrift keys: Import never opens that part. Files such as `creds.csv` on a device's SD card are passed over.
- Kismet logs every packet: Import keeps a row for a device each time it moved on 15 m or 5 seconds, and for access
  points and Bluetooth devices only (clients and probes are left out), like WiGLE.

## The log analyzer

![Log analyzer](screenshots/logs-analyzer.png)

Every kind of thing in the log has its own section, with its count on the button:

| Section | What it shows |
|---|---|
| **Overview** | A card per section with its key numbers, and what is worth a look, worst first. Click either to go there. |
| **Alerted** | Everything Drive Alerts and Recon flagged on the drive (Flock, ALPR, Ring and other cameras, body cams, trackers, drones…), and what the Recon signatures find in the log afterwards. Where it was, how sure, why, and whether it followed you. |
| **Wi-Fi** | Every network: name, BSSID, maker, security and the full capabilities, band, channel and frequency, best signal, times heard, first and last heard, and flags (Open, WEP, old WPA, WPS, TKIP only, hidden, factory name, random MAC, Recon match). |
| **Bluetooth** | LE and classic devices: name, address and its kind, maker, manufacturer ID, signal, how far it was heard over, and whether it travelled with you. |
| **Cell** | Towers from the log: operator, cell ID and network code. |
| **LoRa** | Meshtastic and MeshCore nodes (name, role, RSSI, SNR, hops, what kinds of packet each sent, battery, the position it gave of itself) and LoRaWAN networks the Drive Alerts heard. |
| **Aircraft** | Callsign, ICAO address and the country it is registered in, type (helicopter, heavy, drone…), altitude, speed and heading at its closest, how close it came, squawk and what it means. Emergency squawks and military address ranges are flagged. |

In each section:

- **Search** looks through names, addresses, makers and flags. Every word has to match.
- **Filter** builds its menus from what is in the log (security, band, flag, maker, network, type, squawk…). Pick as
  many as you like; each shows as a chip you can close. *Only what has a place on the map* hides the rest.
- **List / Split / Map** picks what is on screen. The map shows everything that passed the filters, with the route
  driven; click a dot to pick it.
- The **details** of what is picked show every field the log kept, with **Copy** and **Show on map**. For a device
  heard from several places, those places are drawn on the map.
- Right-click a row to copy its address or name, or to filter to its kind.
- **Export CSV** saves the rows on screen, with every field, to `~/quartermaster/reports/`.

On a narrow or portrait screen the list goes above the map and the details, and the least important columns step
aside, so nothing ever scrolls sideways. **Esc** or **‹ All logs** goes back to the list.

With a LoRa radio plugged in, each stretch of listening also writes a mesh log (nodes, uploaded to WDGWars and
Wardrift) and a `.lora.jsonl` packet log. See [LoRa](LoRa.md#logs).

## Export

**Export** saves the selected Wi-Fi logs, as one drive, for other mapping tools:

| Format | For | What is in it |
| --- | --- | --- |
| KML | Google Earth, Google My Maps, most GIS tools | The route, every Wi-Fi network in folders by security (open and WEP in red), Bluetooth devices, and every alert, each with its details |
| GPX | GPS tools and route planners | The route as a track with times, and the alerts as waypoints |
| GeoJSON | Web maps, QGIS, scripts | The route, every device and every alert as features with their details |

Devices are placed where [Analyze](Analyze.md) places them. The same works from a terminal, with no window:

```sh
quartermaster-desktop --export ~/quartermaster/logs/WigleWifi_*.csv --format kml --out drive.kml
```

`--format` is `kml`, `gpx` or `geojson`. Without `--out`, the file goes next to the first log.

## Uploads

![API Keys in Settings](screenshots/api-keys.png)

Uploads use Quartermaster's own uploader. Confirmed receipts and pending jobs are saved in a local ledger.
Retryable failures are tried again later; an accepted job stays pending until its service confirms the result.

1. Get your keys:
   - **WiGLE**: wigle.net, Account page, *Show My Token*. You need the API name and the API token.
   - **WDGWars**: wdgwars.pl, Profile, *Generate API key*.
   - **Wardrift**: wardrift.net, Dashboard, *API Keys*.
2. Paste them in **Settings > API Keys** (the bottom of Settings; the upload chip in the top bar opens it) and press
   **Save**. A new key is tested at once, then locked: it shows only its last four characters, with **Test key**,
   **Change** and **Remove**, so it can't be typed over by accident. Each site's line shows how many logs it has
   been sent.
3. With **Automatic** uploads on in Settings, finished logs go up whenever the computer is online. **Upload now**
   (next to API Keys) sends them at once.

Keys are kept on this computer only, in a file only your user can read.

### Upload from the Logs page

The bar above the logs says how the uploads stand: what is being sent and where, how many logs a site still lacks,
and why the last try failed (no internet, a key refused…) with when the next try is.

- **Tap a log's WiGLE, WDGWars or Wardrift cell** to send that log to that site only. A cell says *✓ sent*, *waiting*,
  *refused* (tap to try again), *no key* (tap to add one), *queued*, *sending…*, *recording* (the drive is still
  going) or *—* (that site doesn't take this kind of log). Point at a cell to see what the site said.
- **Upload** opens a destination menu for the picked logs (Ctrl or Shift picks several). Choose **All eligible
  destinations** or a specific site. Aircraft and mesh selections offer only WDGWars and Wardrift; a site without
  a saved key is disabled. The right-click **Upload to** menu offers the same choices. Inside an opened log,
  **Upload** continues to send it with the rest of its drive to every eligible configured site.
- **Upload all** offers the same destination choices for all finished eligible logs. Logs the chosen site refused
  before get another try, except those held for review.

These work with Automatic uploads off too: then only explicitly admitted work is sent. Choosing a destination
does not change Automatic uploads, cancel earlier queued work, or stop status checks for an accepted server job.
With Automatic uploads on, its existing uploads to other configured sites continue. A note reports the outcome
for the destination you chose. A saved confirmed receipt prevents an unchanged log from being sent to the same
site again.

The same keys show your own numbers on each site on the [Stats](Stats.md) page.


## Receipts and interrupted uploads

A queued WDGWars job is not a completed upload. Desktop saves its job ID and polls for the result, including
after restart. Aircraft and mesh submissions retain confirmed part progress before sending another part.
A Wardrift aircraft receipt distinguishes records parsed from records credited; incomplete or malformed
confirmation does not mark a log sent. Point at a status cell for the service's explanation.

A manual upload captures the selected files and configured destinations. Adding logs or keys afterward does
not silently expand that request. Stopping prevents the next request; an HTTP request already in progress may
finish within its timeout. The UI can continue reading status while the worker persists admission or receipts.

A damaged upload ledger is preserved and files with uncertain history are held for review. An interrupted
submission without a saved receipt is also held: the server may have accepted it before the app stopped.
Automatic uploads and **Upload all** do not clear review holds. Check the service or restore a trusted backup
first, then select the individual recording and destination for an explicit retry if necessary. Choosing one
destination leaves other sites' review holds and receipts unchanged. Retrying an accepted submission
or deleting history can cause duplicates. A saved queued job remains pollable without resubmitting its file.
Receipts use the source file's size, timestamps and filesystem identity, so an atomic replacement does not
inherit a previous success merely because its name and timestamp match. Imported logs, other-device recordings
and local no-GPS companions remain excluded.

## Recording recovery and visit counts

Final summary row counts follow individual visits even when a device leaves memory and returns later.
Live and checkpoint counts are provisional until all recording parts finish. If storage cannot save older
visits, Wardrive pauses observation recording, displays a warning and retries automatically. Restore free space
or write access; the pause ends after a durable save succeeds.

Startup finishes recoverable journals and preserves damaged or ambiguous originals in `logs/.recovery`.
When files are present, Logs displays **Open recovery files**. These private files are not upload candidates,
and existing finished recordings are never overwritten by recovery. Missing observations that never reached
disk cannot be reconstructed; incomplete accounting is retained for review rather than presented as exact.
