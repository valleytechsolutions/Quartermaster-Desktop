# LoRa

![LoRa](screenshots/lora.png)

Plug a LoRa radio into a USB port and the **LoRa** page fills itself: every Meshtastic and MeshCore node it hears,
on the map and in a list, with every packet logged. There is nothing to set up and no button to press. While you
wardrive, the nodes are drawn on the Wardrive map too, with a LoRa bar of what is heard (see
[Wardrive](Wardrive.md#everything-else-you-plug-in)).

## Radios that work

- **Meshtastic** nodes on USB: Heltec V3 and V4, Heltec Wireless Tracker and T114, LILYGO T-Beam, T-Echo, T-Deck and
  T3-S3, RAK WisBlock (4631), Station G2, SenseCAP T1000-E, and other boards running Meshtastic firmware.
- **MeshCore** companion radios on USB (the "USB" companion firmware).

A new USB serial port is left to the GPS and to Quartermaster Nodes for a few seconds first. After that, if it is
free, Quartermaster asks whether a Meshtastic node or a MeshCore radio is there. A port where a GPS, a Quartermaster
Node or a Dragon Detector answered is never asked, and a LoRa radio is never offered for flashing on the Nodes page.
The radio shows on **Hardware** too, and a note pops up when it is plugged in or pulled out.

## Listen only

Quartermaster reads what the radio hears over the USB cable. It never sends anything over the air and never changes
the radio's settings. The radio still does what its own settings say: a Meshtastic node announces itself now and
then unless its role is **CLIENT_MUTE** or its transmit is off. The **Radio** tab says which. For a fully silent
radio, turn its transmit off in the Meshtastic app before you plug it in.

To use the radio with another app (the Meshtastic app on the computer, say), press **Listening** to turn LoRa off.
That lets go of the radio. Press **Listen** to take it back.

## The map

- **Green** is Meshtastic, **orange** is MeshCore.
- A **diamond** is a router, repeater or room server, a **triangle** a tracker, a **square** a sensor, a **circle**
  anything else.
- A node sits where it says it is. A node that never said where it is sits, dashed and dimmed, where you heard it
  strongest. That spot says where *you* were, not where the node is.
- Pick a node (on the map or in the list) to see every place you heard it from, as dots coloured by signal, with a
  line to the node when its position is known. That is its reach at a glance.
- **Fit map** shows every node at once.

LoRa signal is read differently from Wi-Fi: -120 dBm is still a good LoRa packet. Green is -95 dBm or better, gold
to -108, amber to -118, red below.

## The lists

- **Nodes**: name, network, role, signal, SNR, hops (direct means heard straight from the node), when it was last
  heard and how far away it says it is. Filter by network, search by name or id, and add the nodes the radio already
  had in its own list (dimmed, as they were not heard here).
- **Packets**: the latest packets as they arrive: who, what kind (position, node info, telemetry, text message,
  advert and so on), signal, SNR and hops. Click one to find its node.
- **Radio**: the radio, its port, the region and preset or frequency it listens on, its firmware, and whether it may
  transmit.

Nodes heard through the internet (MQTT) are left out, as the CardputerZero leaves them out.

## Logs

Each stretch of listening is written to the logs folder:

- `quartermaster_<time>.mesh.json.gz` and `.mesh.csv`: the nodes heard, in Quartermaster's mesh format. These are
  uploaded to WDGWars and Wardrift with your other logs.
- `quartermaster_<time>.lora.jsonl`: every packet, one per line (format `quartermaster-lora-1`): time, node, kind,
  signal, SNR, hops, where you were, and where the node said it was. **Message text is never saved**, only that a
  text was sent.

During a wardrive the LoRa logs take the wardrive's name, so a drive's Wi-Fi, mesh and packet logs sit together.
Nothing is written until a packet is heard. If the power goes, the next start finishes the logs.
