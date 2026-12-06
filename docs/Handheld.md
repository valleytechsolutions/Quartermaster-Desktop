# Handheld edition

The **handheld edition** is Quartermaster Desktop tuned for the HackberryPi CM5 and the ClockworkPi uConsole: a
Raspberry Pi Compute Module with a small screen that the CPU draws. Nothing is taken out. Every page, tab, alert,
upload and radio works as on a laptop; what changes is how often the things that only look nicer are drawn, so the
Compute Module keeps its time for scanning and answers a finger or a key at once.

It is called **Handheld mode** in the app (Settings > Display).

## What it changes

| | Laptop | Handheld mode |
| --- | --- | --- |
| Maps gliding, zooming and following you | 30 frames a second | 20 frames a second |
| Recon's radar sweep | 30 frames a second | 20 frames a second |
| Recon's signal bars | 25 steps a second | 15 steps a second |
| A flicked list gliding on | 60 frames a second | 30 frames a second |
| The boot animation | 60 frames a second | 30 frames a second |
| Recon placing devices on the screen thread | up to 100 ms of each second | up to 40 ms of each second |
| Offline map tiles rendered at once | 2 | 1, so drawing never waits behind both |
| Offline map tiles kept ready | 240 | 480, so panning back does not render them again |
| Downloaded map tiles kept in memory | 256 | 512 |
| Python's garbage collector | as Python sets it | what the app made at start is set aside, and full collections come less often |

Wi-Fi and Bluetooth scanning, logging, alerts and their tones are not slowed down at all.

What you may notice: the map's glide and the radar's sweep are a little less fluid, and with a crowd of devices
around, Recon takes a few more seconds to place each one on the radar (every one is still placed).

## When it is on

- **Automatic** (the default): on for a HackberryPi CM5 or a uConsole, off on every other computer. The device is
  known from the installer ([hackberry.sh](HackberryPi.md), [uconsole.sh](uConsole.md)), or from the board and the
  screen: a Compute Module 5 with a 720 x 720 screen is a HackberryPi, a Compute Module 4 or 5 with a 1280 x 720
  screen is a uConsole.
- **On**: on any computer, for another small or slow one (a Pi cyberdeck, say).
- **Off**: everything at full speed, on a handheld too.

The choice comes on when the app opens; **Restart now** under it reopens the app. About shows the device and
whether Handheld mode is on.

`QMDESK_DEVICE=hackberry`, `QMDESK_DEVICE=uconsole` or `QMDESK_DEVICE=none` before `quartermaster-desktop` overrides
what the app finds.

## On a laptop

Nothing changes. With Handheld mode off (as it is on every laptop), each value is the one in the left column, the
same as before the handheld edition existed, and the tests check exactly that.
