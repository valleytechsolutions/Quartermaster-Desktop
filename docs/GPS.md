# GPS

A wardrive needs a position. Wi-Fi and Bluetooth are heard without one, but **nothing is written to the log until the
GPS has a fix**: a row with no place is no use to WiGLE, WDGWars or Wardrift. Aircraft and LoRa nodes carry their own
positions, so their logs do not wait.

While a wardrive runs without a fix, the Wardrive page says so: the GPS chip on the map turns red with
**No GPS fix · not logging**, the radio line above the map counts how long it has been, and a message pops up once
(again each time the fix is lost for long enough). The **Hardware** page's GPS card says why the GPS is not reading.

A short loss in the middle of a drive (a tunnel, an underpass, a moment of bad accuracy) costs nothing: a network or
Bluetooth device heard **only** while the fix was gone is logged once the fix comes back, placed on the way between
the two fixes for the moment it was heard. Its accuracy is widened by how far you could have driven since the nearer
fix. A gap longer than two minutes, or a place that would be worse than 250 m, is not logged.

## Where the position comes from

**Settings > GPS source**:

- **Auto** (the default) uses gpsd when it runs, else finds a USB receiver by itself.
- **gpsd** reads only gpsd (`127.0.0.1:2947`).
- **USB (ttyUSB0)**, **USB (ttyACM0)** and any receiver the app sees plugged in, by its port.
- **Other port...** asks for any device path: `/dev/ttyUSB1`, `/dev/rfcomm0` (a Bluetooth GPS), a
  `/dev/serial/by-id/...` name that stays the same across reboots, or a pty that a bridge program makes.
- **Off**.

The path can also go straight into the engine's settings file as `"gps_source": "/dev/..."`.

## Bring your own GPS

Any program that can write NMEA can be a GPS: a phone app, a Meshtastic node's own GPS, a receiver on another
computer. The dependable route is **source → pty → gpsd → GPS source: gpsd**:

```sh
# a pty pair: the bridge writes NMEA into one end, gpsd reads the other
socat -d -d pty,raw,echo=0,link=/tmp/gps-in pty,raw,echo=0,link=/tmp/gps-out &
sudo gpsd -n -N /tmp/gps-out &
your-bridge > /tmp/gps-in
```

Then set **GPS source** to **gpsd**. `cgps` or `gpspipe -w` shows what gpsd makes of it.

Things that cost time if you do not know them:

- **gpsd throws away a GGA with an empty satellite count.** A well-formed `$GPGGA` with real coordinates but a blank
  satellites field leaves gpsd at `mode 1` (no fix). Worse, sent beside a good `$GPRMC` it wipes the RMC's fix every
  second, so the fix flickers. If your source has no satellite count, send **RMC alone**.
- **Altitude without GGA:** Garmin's `$PGRMZ,<feet>,f,3*hh` carries altitude with no satellite field, and gpsd turns
  RMC + PGRMZ into a 3D fix. The app logs that altitude with no changes.
- **gpsd does not quit when its device goes away.** After a reboot a pty that no longer exists leaves gpsd running
  with no device and no fix. Start gpsd after the bridge, or from the same service.
- **Native-USB boards need DTR.** Many ESP32-S3 and nRF52 boards send nothing until the host raises DTR; a board on
  a USB-to-UART bridge (CP210x, CH340) resets when it is raised instead.
- **A Meshtastic node's broadcast position is rounded** by the channel's position precision (hundreds of metres).
  Use the node's own local position, not what it broadcasts, and set its GPS update interval to a few seconds; the
  factory 120 s gives one point every couple of kilometres at road speed.

## Accuracy

**Settings > GPS accuracy needed** holds rows back until the fix is at least that good (HDOP). Leave it on *Any fix*
for a source that sends no HDOP.
