# Getting started

## What you need

| | Needed? | Notes |
| --- | --- | --- |
| A Wi-Fi adapter | Yes | The built-in one works. More USB adapters scan more bands at once, and a spare one lets Deep scan listen. A 6 GHz (Wi-Fi 6E or 7) adapter finds 6 GHz networks. |
| Bluetooth | Recommended | The built-in one works. |
| A GPS receiver | For wardriving | Any USB GPS (u-blox and the like), or one already served by `gpsd`. Without a fix, nothing is logged. |
| An RTL-SDR stick | For Aircraft | Any RTL2832U stick with a 1090 MHz antenna. |
| Quartermaster Nodes | Optional | ESP32-C5, C3, C6 and S3 boards scanning beside your adapters. |

## The demo first

```sh
quartermaster-desktop --demo
```

The demo plays a made-up drive through the real engine, with made-up networks, cameras, trackers and planes. Nothing
is uploaded. It is the quickest way to learn the pages.

![The boot screen](screenshots/boot.png)

## Your first drive

1. Plug in your GPS and adapters, then start the app.
2. Wait for the green **GPS** chip at the top. The [Hardware](#the-pages) page shows what was found.
3. Optional: in [Settings](Settings.md) press **Use Maximum coverage** for the most thorough scanning, and download
   the maps of your area under **Offline maps**.
4. On the **Wardrive** page press **Start wardrive**. The numbers count up, the map follows you, and the list fills.
5. Press **Stop wardrive** when you are home. The log is closed and, with keys saved and Automatic uploads on, sent to
   WiGLE, WDGWars and Wardrift.

## The pages

| Page | |
| --- | --- |
| Wardrive | Numbers, map and live list while you log. |
| Recon | Radar of what is around you, flagged devices and alerts. |
| Foxhunt | Walk or drive to one device. |
| Aircraft | Live plane map from an RTL-SDR stick. |
| Plan | Plan a drive along the streets, then drive it turn by turn. |
| Logs | Every log and where it has been uploaded. |
| Uploads | Your keys for WiGLE, WDGWars and Wardrift, and Upload now. |
| Hardware | Everything plugged in: Wi-Fi, Bluetooth, GPS, RTL-SDR and ESP32 boards, and the fix for any adapter that does not start. |
| Nodes | Quartermaster Nodes: add, pair and flash ESP32 boards. See [Hardware and nodes](Hardware-and-nodes.md). |
| Settings | Every Quartermaster setting, scan profiles and offline maps. |
| About | Version, engine version and credits. |

## Keyboard

| Keys | |
| --- | --- |
| Alt+1 to Alt+9, Alt+0 | Open the first ten pages, in the order of the sidebar |
| F11 | Full screen on and off |
| F9 | Big map on the Wardrive page: hide the live list |
| Ctrl+Q | Quit. A running wardrive is saved first. |
| Mouse wheel, + and − buttons | Zoom a map |
| Drag | Move a map. **Follow** brings it back to you. |

## Start options

| Option | |
| --- | --- |
| `--demo` | A made-up drive. Nothing is uploaded. |
| `--windowed` | Start in a window instead of full screen. |
| `--no-splash` | Skip the boot animation. |
| `--version` | Print the version. |
