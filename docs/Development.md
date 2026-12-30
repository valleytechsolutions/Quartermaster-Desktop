# Development

The app is Python with Qt for Python (PySide6). Standard map, radar and plane views are drawn with QPainter,
without an embedded browser engine. The optional MapLibre map backend uses QtWebEngine.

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

For longer checks, run `python tools/scan-soak.py --minutes 60 --report scan-soak.json` and
`python -X faulthandler tools/gui-soak.py --minutes 15 --report gui-soak.json`. The first exercises simulated
USB allocation and worker cleanup. The second repeatedly disposes popups, summaries and rotation helpers
while a background worker allocates objects and a map repaints. Both record memory samples; neither uses
physical radios or proves an overnight drive.

`qtgc.install()` belongs immediately after QApplication creation, before workers start. Python cyclic
collection then runs from a GUI timer, preventing allocating background workers from disposing unreachable
Qt widgets during painting. Reference counting remains enabled. Do not call `gc.collect()` or re-enable
automatic collection from a worker. Older cycles are reclaimed on the GUI thread once a minute. See
[Qt thread ownership](https://doc.qt.io/qt-6/threads-qobject.html) and
[Python's garbage collector interface](https://docs.python.org/3/library/gc.html).

For source installations, use Python 3.12 or an updated Python 3.14 (3.14.5 or later). The observed Windows
3.14.2 dump resolved to `mark_stacks` in `gc.c:1509`, reached during automatic incremental collection on a
history reader. Desktop's scheduler uses generations 0 and 2 explicitly, avoiding that incremental path.
Python itself reverted the early 3.14 incremental collector in 3.14.5; see the
[Python 3.14 GC notes](https://docs.python.org/3/whatsnew/3.14.html#garbage-collection). The packaged Windows
build uses Python 3.12; current Python/Qt source environments have their own CI job.

## Screenshots

```sh
QT_QPA_PLATFORM=offscreen python3 tools/screenshots.py
```

Takes every page from the simulated drive into `docs/screenshots`, with a made-up town drawn by the offline map renderer.

`python tools/render-tour.py` produces silent animated GIFs and static PNG alternatives in `docs/media`.
Both renderers isolate configuration, accounts, data and caches before importing the app. Use synthetic fixtures
for published media, and inspect the finished images before committing them.

## Wiki publishing

`docs/` is the source for the GitHub wiki. Run `python tools/prepare-wiki.py PATH_TO_WIKI_CHECKOUT` to prepare its
pages; the script translates repository-relative links and uses repository-hosted images. Review the diff, then
commit and push the separate wiki checkout with the usual maintainer credentials. This command does not publish
anything itself. Initialize the wiki Home page in GitHub before its first clone if GitHub reports it is missing.

## A newer engine

Recording, Bluetooth, upload receipts and worker lifetimes include selective 1.5.15 ports.
Read [the Desktop integration inventory](../engine/PARITY.md) for owning modules, regression coverage and
platform boundaries. Managed scanning also includes the earlier 1.5.14 integration. Read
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
