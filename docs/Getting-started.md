# Getting started

## What you need

| | Needed? | Notes |
| --- | --- | --- |
| A Wi-Fi adapter | Yes | The built-in one works. More USB adapters scan more bands at once, and a spare one lets Deep scan listen. A 6 GHz (Wi-Fi 6E or 7) adapter finds 6 GHz networks. |
| Bluetooth | Recommended | The built-in one works. |
| A GPS receiver | For positioned wardriving | USB NMEA, LG290P, selected Meshtastic GPS or `gpsd`. Optional [local recording](Settings.md#recording-and-gps) preserves observations without a fix. |
| An RTL-SDR stick | For the RTL-SDR page: Aircraft, Waterfall, Radio, Spectrum and Sensors | Any RTL2832U stick. A 1090 MHz antenna for aircraft. A second stick lets two of them run at once. |
| Quartermaster Nodes | Optional | ESP32-C5, C3, C6 and S3 boards scanning beside your adapters. |

![The boot screen](screenshots/boot.png)

## Your first drive

1. Plug in your GPS and adapters, then start the app.
2. Wait for the green **GPS** chip at the top. The [Hardware](#the-pages) page shows what was found.
3. Optional: in [Settings](Settings.md) press **Use Maximum coverage** for the most thorough scanning, and download
   the maps of your area under **Offline maps**.
   On a laptop the battery chip beside the clock shows the charge (hover it for the time left). It turns amber at
   20% and red at 10%, with a warning as it passes 20%, 10% and 5%. Machines without a battery don't show it.
4. On the **Wardrive** page press **Start wardrive**. The numbers count up, the map follows you, and the list fills.
5. Press **Stop wardrive** when you are home. The log is closed and, with keys saved and Automatic uploads on, sent to
   WiGLE, WDGWars and Wardrift.

## The pages

| Page | |
| --- | --- |
| Wardrive | Numbers, map and live list while you log. |
| Recon | Radar of what is around you, flagged devices and alerts. |
| Foxhunt | Walk or drive to one device. |
| RTL-SDR | Everything an RTL-SDR stick does, in tabs: the live plane map, a live waterfall receiver, Radio, Spectrum, Sensors and the stick's check and settings. See [RTL-SDR](RTL-SDR.md). |
| Plan | Draw a drive to cover. |
| Logs | Every log and where it has been uploaded. Open one to see everything in it, kind by kind, on a map. |
| Bookmarks | Signals you kept for later, and every time and place you heard them. See [Bookmarks](Bookmarks.md). |
| Hardware | Everything plugged in: Wi-Fi, Bluetooth, GPS, RTL-SDR and ESP32 boards, and the fix for any adapter that does not start. |
| Nodes | Quartermaster Nodes: add, pair and flash ESP32 boards. See [Hardware and nodes](Hardware-and-nodes.md). |
| Settings | API Keys for WiGLE, WDGWars and Wardrift with Upload now, every Quartermaster setting, scan profiles and offline maps. |
| About | Version and engine, check for updates, keyboard shortcuts, the guide, reporting a problem, and the details of this computer to paste into a bug report. |

## Keyboard

| Keys | |
| --- | --- |
| F5 | Start or stop the wardrive, from any page |
| Alt+1 to Alt+9, Alt+0 | Open the first ten pages, in the order of the sidebar |
| Ctrl+B, or the logo | Wide or compact side bar (both keep every name). Under 1100 pixels wide it starts compact. Drag its right edge in for icons only. |
| F1 | Every shortcut on one card |
| Ctrl+Shift+R | Turn the screen a quarter, clockwise. See [Screen rotation](Screen-rotation.md). |
| F11 | Full screen on and off |
| Ctrl+Q, or **Quit** in the side bar | Quit. A running wardrive or Recon is saved first. |
| Mouse wheel, + and − buttons, double-click | Zoom a map |
| Pinch with two fingers | Zoom any map: on a touch screen (and move it at the same time), or on a touchpad |
| Drag | Move a map, with the mouse or a finger. **Follow** brings it back to you. |
| M, F, Ctrl+F, Esc | On the Wardrive page: full-screen map, follow, filter the list, back. See [Wardrive](Wardrive.md). |

## Start options

| Option | |
| --- | --- |
| `--windowed` | Start in a window instead of full screen. |
| `--no-splash` | Skip the boot animation. |
| `--version` | Print the version. |
