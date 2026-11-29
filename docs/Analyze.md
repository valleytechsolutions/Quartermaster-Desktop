# Analyze

![Analyze](screenshots/analyze.png)

Analyze turns a finished wardrive into a report you can read in a minute and dig into for an hour: the route you
drove, what was found where, how it is secured, the most seen networks, who made the radios, and every alert and
detection placed on the map.

## Open a drive

- **Latest drive** is picked by itself. When a wardrive stops, Analyze shows it the next time you open the page.
- Pick any earlier drive from the **Log** list, or **Every drive together** to see all of them as one.
- **Open file…** reads any WiGLE CSV log, plain or gzipped (`.csv.gz`), from another wardriver, a phone app or a
  friend. Several files can be picked at once.
- On the **Logs** page, pick a Wi-Fi log and press **Drive report** (double-click opens the
  [log analyzer](Logs-and-uploads.md#the-log-analyzer) instead).

Rows with no position are left out and counted at the bottom of the Overview.

## The tabs

| Tab | What it shows |
| --- | --- |
| **Overview** | Plain-language findings, most important first; security ring; bands; new devices minute by minute. Click a minute to see where you were. |
| **Map** | The route as a heat line (hot where the most was new), every device where it most likely was, and alert pins. Click anything for its details, with lines to where it was first, strongest and farthest heard. Colour dots by band, security or signal. |
| **Security** | Open, WEP, WPA, WPA2, WPA2/WPA3, WPA3, Enhanced Open and Enterprise, with what each means. What the network names say (factory names, phone hotspots, vehicles, printers, public hotspots, smart home). Hidden, WPS, TKIP and ad hoc networks. A list of networks worth a look. |
| **Most seen** | Network names on the most access points, the most logged devices, the strongest networks, devices that travelled with you, and channel use per band. |
| **Vendors** | Who made the Wi-Fi and Bluetooth radios (OUI), how many hide behind private addresses, and the address blocks seen most. |
| **Alerts** | Every alert and detection by kind, with time, confidence, evidence and place. Click a row to see it on the map with every place it was heard from. |
| **Devices** | Every device in the drive. Filter by type, by flagged, or by name, address, vendor or security. |

![Analyze map](screenshots/analyze-map.png)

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
offline, holds a picture of the map, and prints well. Share it, attach it, or keep it with the log.

![Analyze security](screenshots/analyze-security.png)

Analyze only reads logs. Like the rest of the app it is listen-only: nothing is joined or sent to.
