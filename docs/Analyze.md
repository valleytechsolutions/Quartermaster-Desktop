# Analyze

![Analyze](screenshots/analyze.png)

Analyze turns a finished wardrive into a report you can read in a minute and dig into for an hour: the route you
drove, what was found where, how it is secured, the most seen networks, who made the radios, and every alert and
detection placed on the map.

## Open a drive

- **Latest drive** is picked by itself. When a wardrive stops, Analyze shows it the next time you open the page.
- Pick any earlier drive from the **Log** list, or **Every drive together** to see all of them as one. Imported
  drives are in the list too, marked *imported* with the device they came from.
- **All logs** (or **Every log ever saved** in the list) reads every log this computer made and every log you
  [imported](Logs-and-uploads.md#import-logs-from-other-devices) from your other devices, as one report: every
  network you ever logged, where, and how it is secured. With many logs this takes a while (a few minutes for
  millions of sightings); the line under the list says how far it is. **Time** then shows the time spent driving and
  over how many days. It is not read again by itself: press **Reload** after a new drive or import.
- **Open file…** reads any log [Import](Logs-and-uploads.md#import-logs-from-other-devices) reads (a WiGLE CSV from
  another wardriver, a phone app or a friend, Kismet, NetStumbler, a Biscuit backup …). A file from outside your logs
  is imported first, so it also shows on the Alerts map and in Sightings, then it is shown. It is never uploaded.
  Several files can be picked at once.
- On the **Logs** page, pick a Wi-Fi log and press **Drive report** (double-click opens the
  [log analyzer](Logs-and-uploads.md#the-log-analyzer) instead).

Rows with no position are left out and counted at the bottom of the Overview.

The counters across the top open what they count: **Wi-Fi** and **Bluetooth** list those devices, **Detections**
opens the Alerts tab, **At risk** opens Security, and **Driven** and **Time** show the route. They stay on the Overview
and the chart tabs; the Map, Alerts and Devices tabs give their room to the map and the list (and on a short screen,
such as an 8" laptop at 960×600, the chart tabs do too).

## The security grade

Every Wi-Fi network scores what its security is worth: WPA3 and Enterprise 100, WPA2/WPA3 88, Enhanced Open 80,
WPA2 70, WPA 25, WEP 5 and Open 0, less 10 for WPS and 15 for TKIP. The grade is the average: **A** from 85,
**B** from 72, **C** from 58, **D** from 42, and **F** below. It describes the neighbourhood you drove through,
not your own network.

## The tabs

| Tab | What it shows |
| --- | --- |
| **Overview** | The security grade (A to F) beside a sketch of the route and your pace: average and top speed, devices found per km and per minute. Findings with a severity (High, Medium, Good, Info), most important first; click one to open its tab. Security ring, bands, a running total of what was found, signal strength, and new devices over the drive. Click a bar to see where you were. |
| **Map** | The route as a heat line (cool where it was quiet, hot where the most was new, with its key on the map), every device where it most likely was, and alert pins. Click anything for its details, with lines to where it was first, strongest and farthest heard. Colour dots by band, security or signal. |
| **Security** | Open, WEP, WPA, WPA2, WPA2/WPA3, WPA3, Enhanced Open and Enterprise, with what each means. What the network names say (factory names, phone hotspots, vehicles, printers, public hotspots, smart home). Hidden, WPS, TKIP and ad hoc networks. A list of networks worth a look. |
| **Most seen** | Network names on the most access points, the most logged devices, the strongest networks, devices that travelled with you, and channel use per band. |
| **Vendors** | Who made the Wi-Fi and Bluetooth radios (OUI), how many hide behind private addresses, and the address blocks seen most. |
| **Alerts** | Every alert and detection on one map, over the way **every drive you have logged** went. **This drive** or **Every drive**, kinds to pick, a time range and Alerted only. Pick one to see every drive it was heard on, with when, how often and how strongly; pick a drive to see where you were when it was heard. See below. |
| **Devices** | Every device in the drive. Filter by type, by flagged, or by name, address, vendor or security. |

![Analyze map](screenshots/analyze-map.png)

## Every alert over every drive

![Analyze alerts](screenshots/analyze-alerts.png)

The Alerts tab answers "where was that, and when did I pass it?" months later.

- **The map is built from your drives.** Each drive you have logged is drawn as a thin line: the streets you covered.
  Streets you drive often come out brighter, and a street with a line and no pin was driven with nothing found on it.
  The ⟿ button on the map turns the lines off.
- **Every alert sits on top**, where it was heard, in its kind's colour (solid when it raised an alert, pale when it
  was only detected). Pins that would overlap become one with a count; click it to come closer.
- **This drive** shows the alerts of the drive open in Analyze, with its route lit and your other drives faint under
  it for context. **Every drive** shows them all; pick a time range to look back a week, a month or a year.
- **Pick an alert** (on the map or in the list) and the drives it was heard on light up. **When and where it was
  detected** lists each of those drives, newest first, with the time it was first heard, how many times and the best
  signal. Click a drive to light that drive alone and mark where you were on it at that moment ("You were here ·
  14:03"). **Analyze ›** opens that whole drive.
- Deleted logs stay: when you delete a log on the Logs page, its alerts and its route are kept, so last spring's Flock
  camera is still on the map. Only a drive you **Discard** is forgotten.
- Esc goes back to the list; F shows everything.

The same alerts, with more filters (moving or fixed, 2+ drives, new, hidden, search) and exports, are on the
[Sightings](Sightings.md) page; **Sightings ›** opens the picked one there. The Overview's **Alerts on this drive**
bars open this tab on one kind.

## Where alerts come from

1. **Drive Alerts and Recon logs.** Wardrive and Recon save every detection in `~/quartermaster/recon/` with where
   you were each time. Analyze matches them to the drive by time. These are the most detailed: confidence, evidence,
   owner (for some trackers), and whether a device was following you.
2. **The Recon signatures, run over the log.** Analyze also checks every name and address in the WiGLE log with the
   same signatures Recon uses. This finds cameras, trackers and hacker tools in logs from any device, even with no
   alert log. These are placed where the signal was strongest.

An *alert* is a detection that passed your Drive Alerts settings. The rest are listed as detections.

## Travelled with you

A device heard more than 400 m apart over more than 3 minutes is listed under **Travelled with you**. Most are
buses, other cars and phones in traffic. A tracker-like device on that list is called out on the Overview.

## Vendors

The maker behind each address comes from the IEEE list. Analyze reads the copy most Linux systems already have
(Wireshark, nmap, arp-scan or ieee-data install one). With none, **Vendors > Get vendor list** saves the IEEE list
once, about 6 MB, to `~/.local/share/quartermaster-desktop/oui.csv`. Bluetooth makers that the log names (Apple,
Samsung, Google and others) show without it.

## Export a report

**Export report** saves the whole analysis as one HTML file in `~/quartermaster/reports/` and opens it. It works
offline: the map picture, the charts and the logo are all inside the file. It is laid out as a survey report:

1. **Cover**: the date, the log and device it came from, a report number, and the security grade.
2. **Executive summary**: eight headline numbers and every finding with its severity.
3. **Route**: the map without buttons, with distance, time, speeds and a colour key.
4. **Activity**: the running total of what was found, and new devices over time.
5. **Security**: the ring, how the grade is worked out, what each kind means, flags, what the names say, and the
   networks worth a look.
6. **Spectrum**: bands, signal strength and channels on 2.4, 5 and 6 GHz.
7. **Networks and devices**: most common names, most seen, strongest, and what travelled with you.
8. **Vendors**: Wi-Fi and Bluetooth makers and the address blocks seen most.
9. **Detections**: every alert and detection, by kind and in full.
10. **Device inventory**: every radio heard (up to 5,000), with a search box, Wi-Fi and Bluetooth filters, and
    sorting by any column.
11. **Method and notes**: how each number was worked out.

The contents bar stays at the top while you scroll. Every table sorts when you click its heading. The report follows
your system's light or dark mode, and the ◐ button switches it. Printing (or **Save as PDF**) gives clean pages
on white.

![Analyze security](screenshots/analyze-security.png)

Analyze only reads logs. Like the rest of the app it is listen-only: nothing is joined or sent to.
