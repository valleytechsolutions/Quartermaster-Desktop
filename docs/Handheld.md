# Handheld mode

Quartermaster Desktop fits the [HackberryPi CM5](HackberryPi.md) square screen and the
[ClockworkPi uConsole](uConsole.md) widescreen. Both layouts keep the same pages and keyboard shortcuts.

## Choose a mode

Open **Settings → Display → Handheld mode**. The line below the selector shows the current state.
A change takes effect the next time you open the app. **Restart now** reopens it immediately.

- **Automatic** enables the handheld settings on a recognized HackberryPi CM5 or uConsole.
- **On** enables them on any computer.
- **Off** uses the desktop rendering settings. Device-specific battery support stays available.

The device installer records your model. Without that record the app checks the board and panel at startup.
It recognizes a CM5 with a 720 × 720 panel, a CM4 or CM5 with a 1280 × 720 panel in either orientation,
or a board whose model names the uConsole. A laptop with the same screen size keeps its desktop settings.

To override detection for one launch, set `QMDESK_DEVICE` to `hackberry`, `uconsole` or `none` before
`quartermaster-desktop`. An explicit **On** or **Off** choice still takes precedence for rendering.

## How the display changes

The built-in map groups incoming tiles into one redraw per 50 ms window. Panning and keyboard input can draw
immediately. A full repaint also cancels any pending tile redraw. A hidden map schedules no new tile redraws.

| Display setting | Desktop | Handheld |
| --- | --- | --- |
| Map following a moving position | 30 fps | 20 fps |
| Radar sweep | 30 fps | 20 fps |
| Signal bars | 25 updates/s | 15 updates/s |
| Touch scrolling after a flick | 60 fps | 30 fps |
| Startup animation | 60 fps | 30 fps |
| Position calculation budget on the UI thread | 100 ms | 40 ms |
| Drawing threads per tile renderer | 2 | 1 |
| Rendered images per renderer | 240 tiles | 240 tiles, 48 MiB budget |
| Prepared source data per renderer | 96 MiB | 32 MiB |
| Raster fallback per map | 256 tiles | 256 tiles, 32 MiB budget |

The frame rates are targets. At lower rates the animations may look less fluid. A busy view may take longer
to place all its markers. The cache evicts the least recently used images first and keeps the newest tile even
if that tile alone exceeds the budget. These limits apply to individual caches, not total app memory.

## Test coverage

The layout tests use simulated 720 × 720 and 1280 × 720 screens, including shorter windows with a desktop
panel. Hardware checks for touch, trackball, battery reporting and power use remain open on both boards.
