# ClockworkPi uConsole (uConsole app)

The **uConsole app** is Quartermaster Desktop set up for the ClockworkPi uConsole with a Raspberry Pi Compute Module 4
or 5: its 5" 1280 x 720 screen, its keyboard and trackball, and its battery. It is the same app as on a laptop, in
the [handheld edition](Handheld.md): every feature, drawn at a pace the Compute Module keeps up with.

## Install: the uConsole app

On the uConsole, with a **64-bit** system (the ClockworkPi image, a community Raspberry Pi OS or Kali image for the
uConsole), open a terminal, paste this line and press Enter:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | bash
```

It runs the normal [installer](Install.md), then:

1. Tells the app it is on a uConsole, so it starts in [Handheld mode](Handheld.md) from the first start.
2. Checks that the battery is there (the uConsole's AXP228 power chip has a driver in the uConsole's own kernels). It
   then shows in the top bar, with warnings at 20, 10 and 5%, and a running wardrive is saved before it runs flat.
3. Turns **Bluetooth** on where it is off (as on a fresh Kali).

It never changes how the computer boots. To open the app every time you log in, run it with `QMDESK_AUTOSTART=1`:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | QMDESK_AUTOSTART=1 bash
```

Update with the **Update** button as on any computer, or run the line again. `uninstall.sh` removes the uConsole
parts too.

## On the 1280 x 720 screen

- Every page is laid out side by side, as on a laptop, and checked at 1280 x 720 (and 1280 x 690, under a panel) by
  the same test that checks laptop, portrait and square screens.
- **M** on the Wardrive page puts the map over the whole screen with the counters on top.

## Keys

| Key | What it does |
| --- | --- |
| **Alt+N** / **Alt+P** | The next or the last page of the side bar |
| **Alt+1** … **Alt+0** | Go to a page |
| **F5** | Start or stop the wardrive |
| **F1** | Every shortcut |
| **M** | Full-screen map on the Wardrive page |
| **Ctrl+F** | Filter the live list |

The trackball moves the pointer, as a mouse does.

## Radios on a uConsole

- The Compute Module's own Wi-Fi and Bluetooth scan with no extra hardware. A USB Wi-Fi adapter on an external
  antenna hears far more.
- A USB GPS is found by itself. A GPS on an expansion board's serial port: in Settings > GPS choose **Other port...**
  and type its port (for example `/dev/ttyS0` or `/dev/ttyAMA0`). Turn the board's GPS on first if it has a power
  switch.
- An RTL-SDR (USB or on an expansion board) and a USB LoRa radio work as on any computer.

## If something is off

- **The app does not know it is on a uConsole**: start it with `QMDESK_DEVICE=uconsole quartermaster-desktop`, or set
  Settings > Display > Handheld mode to **On**.
- **No battery in the top bar**: the system's kernel has no driver for the uConsole's power chip. Use the
  ClockworkPi image or a community image made for the uConsole.
- **32-bit system**: the installer stops. Qt 6 for Python only comes for 64-bit ARM.
