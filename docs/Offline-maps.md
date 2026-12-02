# Offline maps

![Offline maps in Settings](screenshots/settings.png)

Download the streets of an area once, and every map in the app works with no connection.

## Download an area

1. Open **Settings**, find **Offline maps**.
2. Type a name (like *Home*), pick the area (**Around me** at 5, 10, 25 or 50 km, or **What the Wardrive map shows**)
   and the detail (**Streets and buildings**, or **Streets only** for a smaller file). The size is shown before you
   start.
3. Press **Download**. A progress bar shows how far it is; **Cancel** stops it.

A 10 km area of a town is usually a few tens of megabytes. The file appears under **On this computer**.

## Where the maps come from

The app cuts your area out of the free OpenStreetMap builds that [Protomaps](https://protomaps.com) publishes. Only
the tiles of your area are fetched, and the result is one `.mbtiles` file in
`~/.local/share/quartermaster-desktop/maps`. The map is then drawn by the app itself, in a dark style made for it,
with street and place names, and stays sharp at every zoom.

## Map source

| Choice | |
| --- | --- |
| Offline files first, then online | The default. Uses your files where they cover, and the online map elsewhere. |
| Offline files only | Never uses the network for maps. Places with no file use the online map tiles seen before. |
| Online only | Always the online map. |

## The online map

Online, the map comes from [OpenFreeMap](https://openfreemap.org): OpenStreetMap data in the OpenMapTiles layout, the
same data the WDGWars website shows. It is free, needs no key and sets no limit. The app fetches only the tiles on
screen, in the background (the map shows a coarser tile until the sharp one arrives), draws them in the theme's
colours like your offline files, and keeps every one in `~/.cache/quartermaster-desktop/vector` (up to 600 MB, the
oldest go first). So any place the map has shown once works with no signal. Where a vector tile cannot be fetched,
OpenStreetMap picture tiles seen before stand in.

## Map engine

**Settings > Offline maps > Map engine** picks what draws the streets. Everything drawn over them (you, the heat
line, the dots, planes, LoRa nodes, the WDGWars territory, pins, the key and the scale bar) is the same with either.

| Engine | |
| --- | --- |
| Built in | The default. Drawn by the app itself, with nothing more to install. The lightest on small computers. |
| MapLibre | MapLibre GL, the engine the WDGWars website uses. Smooth on a laptop with a graphics chip (it draws with WebGL). |

MapLibre needs Qt's web engine, which the base install leaves out to stay small. Choose MapLibre, press
**Install MapLibre** (about 150 MB, once), then **Restart now**. On a system that uses the distribution's own Qt for
Python, the card shows the `apt` line (or `dnf` on Fedora) to run instead.

MapLibre reads the same maps as the built-in engine, through a small server of the app's own on `127.0.0.1`: your
offline map files first, then the online map from the same disk cache (so a place seen with either engine works offline
with both). Label fonts are fetched once and kept in `~/.cache/quartermaster-desktop/fonts`; until then MapLibre
draws labels with a font of the computer's own. If MapLibre cannot start (no WebGL, for example) the map switches to
the built-in engine by itself and says so. If the map stays blank with MapLibre on, choose Built in again.

## Your own map files

**Add a file…** copies any `.mbtiles` or `.pmtiles` file into the maps folder. Vector files in the Protomaps or
OpenMapTiles schema are drawn in the app's style; raster files (PNG, JPEG, WebP) are shown as they are. You can also
make a file with the `pmtiles` tool:

```sh
pmtiles extract https://build.protomaps.com/<date>.pmtiles home.pmtiles --bbox=-105.1,39.6,-104.8,39.8
```

## Online tiles

Online maps come from `tile.openstreetmap.org`, which asks heavy users to run their own server. To use another
server, start the app with `QMDESK_TILES=https://your.server/{z}/{x}/{y}.png`.
