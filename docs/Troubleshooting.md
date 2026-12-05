# Troubleshooting

**The GPS chip stays red.** Check the GPS card on the Hardware page: while there is no fix, it says next to each
receiver why it is not being read, and what gpsd said.

- *permission denied*: your user is not in the `dialout` group yet (`uucp` on Arch). Log out and back in once after installing.
- *held by another program*: gpsd, ModemManager or a serial terminal has the port. If gpsd runs, set **GPS source**
  to gpsd in Settings, or stop it: `sudo systemctl disable --now gpsd.socket gpsd`.
- *busy: the LoRa radio search / node finder is using it*: it lets go within seconds.
- *no GPS data at any speed*: the port is not a GPS, or the receiver is not sending.

With the receiver being read, indoors a GPS can take minutes to get a fix. For a GPS on another port, a pty or a
phone, see [GPS](GPS.md).

**No Wi-Fi networks.** Make sure Wi-Fi is not switched off (`nmcli radio wifi on`) and that no other tool has the
adapter in monitor mode. The Hardware page lists every adapter and its bands.

**No 6 GHz networks.** Only Wi-Fi 6E and 7 adapters hear 6 GHz (an "AXE" adapter such as the Alfa AWUS036AXML; an
"AC" adapter such as an AC1200 is 2.4 and 5 GHz only). Linux also keeps 6 GHz off until the computer's Wi-Fi country
is set: the Hardware page then shows the adapter's bands with *6 GHz off*. The app sets the country from your time
zone, or from Settings > Country, through the radio helper; without the helper run `sudo iw reg set US` with your
country's code. `iw reg get` shows the country in force.

**"Busy" next to an adapter.** NetworkManager was sweeping the same adapter. The app reads that sweep instead of
starting its own, so nothing is missed; the word only shows while it waits.

**"Radio helper not installed".** Run `./install.sh` again, then log out and back in.

**No Bluetooth devices.** `sudo systemctl enable --now bluetooth`, and check `bluetoothctl show` says *Powered: yes*.

**No sound.** Tones and Foxhunt clicks need `alsa-utils` (`sudo apt install alsa-utils`, `sudo dnf install alsa-utils` on Fedora, `sudo pacman -S alsa-utils` on Arch) and a working sound output.

**No planes.** Press **Check** on the [Stick](RTL-SDR.md#stick) tab of the RTL-SDR page: it says whether the stick is
seen, which tuner it has and whether another program (such as `dump1090`) holds it. Check that the antenna is for
1090 MHz, and try **Gain for aircraft** on Maximum on the same tab.

**A tool on the RTL-SDR page stopped by itself.** One stick does one thing at a time: the tool you start last gets the
stick and the one before stops, and a wardrive keeps its sticks until it ends. A second stick lets two run. See
[RTL-SDR](RTL-SDR.md#one-stick-does-one-thing-at-a-time).

**No sensors.** While you wardrive with Aircraft on, sensors need their own RTL-SDR stick: plug in a second stick, or
turn Aircraft off. Check `rtl_433` is installed (`sudo apt install rtl-433`; `sudo pacman -S rtl_433` on Arch; on Fedora build it from https://github.com/merbanan/rtl_433) and hears something on its own
(`rtl_433 -d 0`). Tyre sensors send only while a car drives, about once a minute, and reach a few tens of metres; a
315 or 433 MHz antenna helps more than the one for planes.

**Car following you? for my own car.** Press **My car** on the [Sensors](Sensors.md) tab while you drive, or mark
your car's tyre sensors with **Mine**.

**The map is grey.** With no connection, online tiles cannot load. Download your area under
[Offline maps](Offline-maps.md). Behind a proxy, the app uses the system proxy settings.

**The window does not start on ARM.** On 64-bit ARM systems based on Debian 12, PySide6 from PyPI may need a newer
system. Debian 13 (trixie) based Raspberry Pi OS and Armbian have it as a package.

**Errors about Qt "xcb".** `sudo apt install libxcb-cursor0 libxkbcommon-x11-0` (Fedora: `sudo dnf install xcb-util-cursor libxkbcommon-x11`).

**It is not in the apps menu, or the menu says it cannot find it.** Run the install line again (see
[Install](Install.md)). The menu entry it writes names the app by its full path, which every menu (Plasma, MATE,
GNOME, Xfce) can find straight away. You can always start it from a terminal with
`~/.local/share/quartermaster-desktop/app/bin/quartermaster-desktop`. If the installer stopped part way, its last red
line says why.

**How do I close it?** **Quit** at the bottom of the side bar, or **Ctrl+Q**. **Window** (or F11) leaves full screen.

Still stuck? Open an issue with the output of `~/.local/bin/quartermaster-desktop --windowed` from a terminal.
