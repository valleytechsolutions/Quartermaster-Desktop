# HackberryPi CM5 (Hackberry app)

The **Hackberry app** is Quartermaster Desktop set up for the HackberryPi CM5: the Raspberry Pi Compute Module 5
handheld with a 4" 720 x 720 touch screen, a BlackBerry keyboard with a trackpad, and a 5000 mAh battery. It is the
same app as on a laptop, with every page laid out for the small square screen, in the
[handheld edition](Handheld.md): every feature, drawn at a pace the CM5 keeps up with.

<img src="screenshots/hackberry-wardrive.png" width="360" alt="The Wardrive page on the HackberryPi's 720 x 720 screen">
<img src="screenshots/hackberry-recon.png" width="360" alt="The Recon page on the HackberryPi's 720 x 720 screen">

## Install: the Hackberry app

On the HackberryPi, with the **64-bit** Raspberry Pi OS, Debian or Kali, open a terminal, paste this line and press
Enter:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/hackberry.sh | bash
```

It runs the normal [installer](Install.md), then:

1. Tells the app it is on a HackberryPi, so it is laid out for the square screen and starts in
   [Handheld mode](Handheld.md) from the first start.
2. Sets up the **battery gauge** (a MAX17048 on I2C bus 11): loads `i2c-dev` at boot, lets the `i2c` group read it
   and adds you to that group. The battery then shows in the top bar, with warnings at 20, 10 and 5%.
3. Turns **Bluetooth** on where it is off (as on a fresh Kali).
4. Checks that the screen overlay is in `config.txt` and, if it is not, says which lines to add. It never changes
   how the computer boots by itself.

Log out and back in once if it says so. To open the app every time you log in, run it with `QMDESK_AUTOSTART=1`:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/hackberry.sh | QMDESK_AUTOSTART=1 bash
```

Update with the **Update** button as on any computer, or run the line again. `uninstall.sh` removes the Hackberry
parts too.

## On the square screen

- Every page stacks its parts as on a portrait screen: the map or radar on top, the lists under it. The side bar is
  folded to icons and the header keeps to one row.
- The counters on Wardrive, Recon and the other pages sit in one slim row, so the map and the radar get the height.
- **M** on the Wardrive page puts the map over the whole screen with the counters on top.
- Every page is checked at 720 x 720 by the same test that checks portrait and laptop screens.

## Keys

The BlackBerry keyboard has no number row or F-key row of its own, so:

| Key | What it does |
| --- | --- |
| **Alt+N** / **Alt+P** | The next or the last page of the side bar |
| **F5** | Start or stop the wardrive (on the keyboard's second layer) |
| **F1** | Every shortcut |
| **F11** | Full screen or window |
| **M** | Full-screen map on the Wardrive page |
| **Ctrl+F** | Filter the live list |
| **Caps Lock** | Turns the trackpad into a scroll wheel, for lists and the map |

Touch works everywhere: tap, drag the map, pinch to zoom, and swipe lists.

## Radios on a HackberryPi

- The CM5's own Wi-Fi and Bluetooth scan with no extra hardware. Its antenna sits under the metal case, so a USB
  Wi-Fi adapter (or the CM5 on an external antenna, `dtparam=ant2`) hears far more. Use the USB 3 ports.
- There is no GPS inside: plug in a USB GPS. It is found by itself (Hardware page).
- An RTL-SDR stick and a USB LoRa radio work as on any computer.
- The speaker is a Bluetooth one: pair it in the system's Bluetooth settings to hear the alert tones.

## If something is off

- **Black screen after installing the OS**: the screen overlay is missing. Add `dtoverlay=vc4-kms-v3d` and
  `dtoverlay=vc4-kms-dpi-hyperpixel4sq` under `[all]` in `/boot/firmware/config.txt`, and leave hardware I2C and
  SPI off (their pins drive the screen).
- **No battery in the top bar**: log out and back in once after installing (the `i2c` group), and check that
  `/dev/i2c-11` is there.
- **The app does not know it is on a HackberryPi** (on another screen, say): start it with
  `QMDESK_DEVICE=hackberry quartermaster-desktop`. `QMDESK_DEVICE=none` turns the Hackberry parts off. Handheld mode alone can be turned off in Settings > Display.
- **32-bit system**: the installer stops. Qt 6 for Python only comes for 64-bit ARM.
