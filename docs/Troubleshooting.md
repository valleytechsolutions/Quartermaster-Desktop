# Troubleshooting

**The GPS chip stays red.** Check the Hardware page. A USB GPS needs your user in the `dialout` group: log out and
back in after installing. If you use `gpsd`, set **GPS source** to gpsd in Settings. Indoors a GPS can take minutes to
get a fix.

**No Wi-Fi networks.** Make sure Wi-Fi is not switched off (`nmcli radio wifi on`) and that no other tool has the
adapter in monitor mode. The Hardware page lists every adapter and its bands.

**No 6 GHz networks.** Only Wi-Fi 6E and 7 adapters hear 6 GHz, and only where the regulatory domain allows it
(`iw reg get`).

**"Radio helper not installed".** Run `./install.sh` again, then log out and back in.

**No Bluetooth devices.** `sudo systemctl enable --now bluetooth`, and check `bluetoothctl show` says *Powered: yes*.

**No sound.** Tones and Foxhunt clicks need `alsa-utils` (`sudo apt install alsa-utils`) and a working sound output.

**No planes.** Check the stick is seen (`rtl_test`), that nothing else (such as `dump1090`) holds it, and that the
antenna is for 1090 MHz.

**The map is grey.** With no connection, online tiles cannot load. Download your area under
[Offline maps](Offline-maps.md). Behind a proxy, the app uses the system proxy settings.

**The window does not start on ARM.** On 64-bit ARM systems based on Debian 12, PySide6 from PyPI may need a newer
system. Debian 13 (trixie) based Raspberry Pi OS and Armbian have it as a package.

**Errors about Qt "xcb".** `sudo apt install libxcb-cursor0 libxkbcommon-x11-0`.

**It is not in the apps menu, or the menu says it cannot find it.** Run the install line again (see
[Install](Install.md)). The menu entry it writes names the app by its full path, which every menu (Plasma, MATE,
GNOME, Xfce) can find straight away. You can always start it from a terminal with
`~/.local/share/quartermaster-desktop/app/bin/quartermaster-desktop`. If the installer stopped part way, its last red
line says why.

**How do I close it?** **Quit** at the bottom of the side bar, or **Ctrl+Q**. **Window** (or F11) leaves full screen.

Still stuck? Open an issue with the output of `~/.local/bin/quartermaster-desktop --windowed` from a terminal.
