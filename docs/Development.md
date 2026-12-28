# Development

The app is Python with Qt for Python (PySide6). The map, radar and plane views are drawn with QPainter, with no
browser engine, so it stays light on small CPUs.

| Folder | |
| --- | --- |
| `qmdesk/` | The desktop app. |
| `engine/` | The Quartermaster engine and its Windows hardware backends. |
| `tests/` | Tests that drive the real engine through a made-up drive. |
| `tools/` | Engine sync and the screenshot script. |
| `docs/` | This wiki. |

## Run from the folder

```sh
./bin/quartermaster-desktop --windowed
```

See [Windows setup and packaging](Install.md#run-or-build-from-source-on-windows) for the PowerShell commands.

## Tests

```sh
QT_QPA_PLATFORM=offscreen python3 -m pytest -q tests
```

The tests need no radios and no network: a simulated drive (only in the tests) runs the real engine, and the offline map tests make their own
map file and serve it locally.

## Screenshots

```sh
QT_QPA_PLATFORM=offscreen python3 tools/screenshots.py
```

Takes every page from the simulated drive into `docs/screenshots`, with a made-up town drawn by the offline map renderer.

## A newer engine

Managed scanning has a selective update from the 1.5.14 development branch. Read
[the scanning provenance and integration notes](../engine/SCANNING_UPSTREAM.md) before
updating those components. The flat-package sync script below predates upstream's
module reorganization and cannot safely perform that migration.

```sh
tools/sync-engine.sh v1.3.1
QT_QPA_PLATFORM=offscreen python3 -m pytest -q tests
```

The sync reapplies Desktop changes, including the Windows backends, before replacing the bundled engine. If the
upstream release changes one of the same lines, Git reports the conflict before the local engine is replaced.

## Environment

| Variable | |
| --- | --- |
| `QMDESK_TILES` | Online tile server, such as `https://your.server/{z}/{x}/{y}.png` |
| `QMDESK_OFFLINE=1` | Never use the network for map tiles |
| `QMDESK_MAP_SOURCE` | `auto`, `offline` or `online` at start (Settings overrides it) |
| `QMDESK_PMTILES` | The map build that region downloads are cut from (a URL or a local `.pmtiles` file) |
