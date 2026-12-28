# Meshtastic GPS

Desktop 0.2.64 can use a USB-connected Meshtastic node as its GPS source without a
separate NMEA bridge or gpsd. This opt-in feature has simulated serial/protocol tests;
physical node acceptance, unplug/replug and outdoor accuracy remain to be confirmed.

1. Enable GPS on the Meshtastic node and set its GPS update interval to 5 seconds in
   the Meshtastic app. Give the receiver a clear view of the sky.
2. Close any other program using the node's serial port, including serial terminals,
   bridges or a gpsd configuration that opens this same device.
3. Stop Wardrive and Recon. In **Settings → GPS**, choose **Meshtastic GPS** for the
   connected port. On Linux, **Other port...** also accepts
   `meshtastic:/dev/serial/by-id/your-device` or `meshtastic:/dev/ttyACM0`. Windows uses
   choices such as `meshtastic:COM7`.
4. Check **Hardware → GPS** for a fresh fix before starting a drive.

The selected port is reserved for GPS. Desktop's LoRa reader releases that node, and
the node finder and firmware list leave the port alone. Other connected radios remain
available. To use this node for LoRa again, select another GPS source or **Off**.

The reader identifies the connected node using `MyNodeInfo`, then accepts only its
own `NodeInfo.position`. It polls the local USB configuration API after each previous
download finishes. It sends no mesh packet and changes no node setting. Positions
from other nodes and mesh broadcasts are excluded.

Position timestamps determine freshness. Repeated cached coordinates do not renew
a fix; data older than 10 seconds, manual fixed positions, missing coordinates and
invalid GPS sources are excluded. This means a node configured to acquire GPS only
every 120 seconds cannot continuously locate a moving wardrive. Keep the computer's
clock correct. Satellite counts, HDOP, speed and altitude are never fabricated when
the node's local database omits them.

Native USB DTR is asserted. A temporary "ready but returned no data" serial error
waits before retrying the same connection, avoiding a reset loop. An unfinished
configuration download times out after 30 seconds and allows reconnection. Stopping
or changing the source closes the port and invalidates the old fix.

If access is denied, the app names the device's serial group (`uucp` on Arch/Omarchy,
usually `dialout` on Debian/Fedora) and advises a reboot after group changes. If the
Bluetooth service is absent, its status suggests `sudo systemctl enable --now bluetooth`;
GPS support does not enable services automatically.

Protocol references: [Meshtastic protobuf definitions](https://github.com/meshtastic/protobufs/blob/master/meshtastic/mesh.proto)
and [firmware node-information conversion](https://github.com/meshtastic/firmware/blob/master/src/mesh/TypeConversions.cpp).
The original integration report is [issue #69](https://github.com/valleytechsolutions/Quartermaster-Desktop/issues/69).
