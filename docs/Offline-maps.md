# Offline maps

![Offline maps in Settings](screenshots/settings.png)

Download an area to keep its streets as a saved map region across restarts. Browsing
a map also caches recently viewed tiles, but that cache is limited and does not
guarantee coverage of a whole area or every zoom level.

## Download an area

1. Open **Settings**, find **Offline maps**.
2. Type a name (like *Home*), pick the area (**Around me** at 5 to 250 km, or **What the Wardrive map shows**)
   and the detail (**Streets and buildings**, **Streets only** for a smaller file, or **Main roads and towns** for a wide area). The size is shown before you
   start.
3. Press **Download**. A progress bar shows how far it is; **Cancel** stops it.

A completed download appears under **Saved regions**. Wait for **Saved …** before
closing the app. A failed, incomplete or canceled download is not listed as a saved
region and does not replace an existing saved file. Restart the app and select
**Offline files and cache only** to check coverage without fetching missing tiles.
The selected area controls coverage; detail beyond its maximum zoom is enlarged
from saved tiles rather than fetched again.
Refreshing a region with the same name waits for active local tile reads before
replacing the file. Both renderers reload the new region's coverage and detail;
the previous region remains usable if publication fails.

## Save the map you are looking at

Press **⤓** on the Wardrive or Aircraft map. It offers to keep the area the map shows (on the Radar and 3D views, all
they reach), with the size of each detail. A wide area can be saved as **Main roads and towns, for aircraft**, which
covers hundreds of kilometres in a small file. You can close the sheet: the download goes on, and the map appears
under **Saved regions** in Settings. On a very narrow Wardrive map the button makes way: use Settings there.

## Where the maps come from

The app extracts your area from the OpenStreetMap basemap builds published by
[Protomaps](https://docs.protomaps.com/basemaps/downloads), using the archive's byte
ranges. This is separate from the public OpenStreetMap raster tile server. The
result is one `.mbtiles` file. **Open folder** opens the actual maps directory:

- Windows: `%LOCALAPPDATA%\Quartermaster Desktop\maps`
- Linux: `$XDG_DATA_HOME/quartermaster-desktop/maps`, or
  `~/.local/share/quartermaster-desktop/maps` when that variable is unset.

Saved region files are not removed by browsing-cache trimming. They remain until
you delete or replace them. Back up these files separately when moving computers.

## Map source

| Choice | |
| --- | --- |
| Offline files first, then online | The default. Uses your files where they cover, and the online map elsewhere. |
| Offline files and cache only | Reads saved region files and previously cached tiles. Does not request missing or stale map tiles. |
| Online only | Uses the online source and its disk cache; skips saved region files. |

A tile that a saved file does not have is taken from another saved file or, unless you chose offline only, from the
online map. A tile that could not be fetched is asked for again after a minute or two, so the map fills in by itself
when the connection comes back.

## The online map

Online vector maps come from [OpenFreeMap](https://openfreemap.org/), which serves
OpenStreetMap data in the OpenMapTiles layout without requiring an API key. The
app requests visible tiles in the background and keeps them on disk for reuse by
both renderers. Its vector browsing cache is limited to 600 MiB; older tiles can
be trimmed. A cached place is available offline only while its required tiles
remain cached. Use **Download** for a saved region instead of relying on browsing
history to cover a trip.

Windows stores this cache in `%LOCALAPPDATA%\Quartermaster Desktop\cache\vector`.
Linux uses `$XDG_CACHE_HOME/quartermaster-desktop/vector`, normally
`~/.cache/quartermaster-desktop/vector`. Cached OpenStreetMap raster tiles remain
available as a fallback in the built-in renderer.

## Map engine

**Settings > Offline maps > Map engine** picks what draws the streets. Everything drawn over them (you, the heat
line, the dots, planes, LoRa nodes, the WDGWars territory, pins, the key and the scale bar) is the same with either.

| Engine | |
| --- | --- |
| Built in | The default. Drawn by the app itself, with nothing more to install. The lightest on small computers. |
| MapLibre + OpenFreeMap | MapLibre GL draws OpenFreeMap and saved vector maps with WebGL. Device markers and local history remain in the desktop app. |

Supported Windows ZIP builds include Qt's web engine: choose **MapLibre +
OpenFreeMap**, then **Restart now**. The built-in renderer remains the default.
When running from source without the optional web engine, choose MapLibre and
press **Install MapLibre**, then restart. The PySide6-Addons version must match
the installed Qt/PySide6 version. A distribution-managed install instead shows
the appropriate package-manager instructions. A package that lacks the optional
engine says so and continues using the built-in renderer.

MapLibre is the renderer; OpenFreeMap is the online tile provider; OpenStreetMap
is the underlying map data. These are complementary parts, not competing local
wardrive databases. See the provider's
[MapLibre integration guide](https://openfreemap.org/quick_start/).

MapLibre reads the same maps as the built-in engine, through a small server of the app's own on `127.0.0.1`: your
offline map files first, then the online map from the same disk cache (so a place seen with either engine works offline
with both). Label fonts are fetched and cached separately in the `fonts` cache
folder, with a 64 MiB total budget and a 4 MiB limit per font range. Older ranges
can be removed when the budget is exceeded. View the map online before relying on MapLibre labels offline; missing
font ranges are not downloaded in offline mode. The built-in renderer uses local
system fonts. If MapLibre cannot start (no WebGL, for example), loses its graphics
context, or its rendering process stops, the map switches to the built-in engine
and says so. If the map stays blank with MapLibre on, choose Built in again.

## Your own map files

**Add a file…** copies any `.mbtiles` or `.pmtiles` file into the maps folder. Vector files in the Protomaps or
OpenMapTiles schema are drawn in the app's style; raster files (PNG, JPEG, WebP) are shown as they are. You can also
make a file with the `pmtiles` tool:

```sh
pmtiles extract https://build.protomaps.com/<date>.pmtiles home.pmtiles --bbox=-105.1,39.6,-104.8,39.8
```

## Online tiles

The built-in renderer retains the OpenStreetMap raster fallback. To use another
compatible raster server, start the app with
`QMDESK_TILES=https://your.server/{z}/{x}/{y}.png`.
The public OpenStreetMap raster service does not permit bulk or offline-prefetch
downloads; Quartermaster's region-download action uses Protomaps archives instead.
See the [OpenStreetMap tile usage policy](https://operations.osmfoundation.org/policies/tiles/).

## Device History remains local

Map-source and renderer choices do not change Device History's Bluetooth or Wi-Fi
database. Search an address or recorded name to find matches across all indexed
local wardrives, including imported Biscuit logs. Choosing a log or trail point
narrows the discovery list; selecting a signal still opens its complete archive
history. Map tiles provide background geography and do not upload those logs or
device identifiers.
