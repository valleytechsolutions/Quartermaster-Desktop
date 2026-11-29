# Logs and uploads

## Logs

![Logs](screenshots/logs.png)

Each wardrive writes one log in **WigleWifi-1.6 CSV**, the format WiGLE, WDGWars and Wardrift all take, to
`~/quartermaster/logs`. The Logs page lists them with their kind, size and when they were saved, and whether WiGLE, WDGWars and Wardrift have each taken them.
Double-click a Wi-Fi log, or press **Analyze**, to open it on the [Analyze](Analyze.md) page.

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

![API Keys at the top of Settings](screenshots/settings.png)

Uploads use Quartermaster's own uploader: each log is sent once to each site, a failed upload is tried again later,
and the state of every log is kept in a ledger.

1. Get your keys:
   - **WiGLE**: wigle.net, Account page, *Show My Token*. You need the API name and the API token.
   - **WDGWars**: wdgwars.pl, Profile, *Generate API key*.
   - **Wardrift**: wardrift.net, Dashboard, *API Keys*.
2. Paste them in **Settings > API Keys** (the top of Settings; the upload chip in the top bar opens it) and press
   **Save keys**. **Test** checks each one, and each site's line shows how many logs it has been sent.
3. With **Automatic** uploads on in Settings, finished logs go up whenever the computer is online. **Upload now**
   (next to API Keys) sends them at once.

Keys are kept on this computer only, in a file only your user can read.

The same keys show your own numbers on each site on the [Stats](Stats.md) page.
