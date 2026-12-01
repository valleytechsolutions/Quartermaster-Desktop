# LoRa

![LoRa](screenshots/lora.png)

Plug a LoRa radio into a USB port and the **LoRa** page fills itself: every Meshtastic and MeshCore node it hears,
on the map and in a list, with every packet logged. Message over the mesh from the **Messages** tab, and pick your
radio's preset (LongFast, LongTurbo and the rest) on the **Radio** tab. While you wardrive, the nodes are drawn on
the Wardrive map too, with a LoRa bar of what is heard (see [Wardrive](Wardrive.md#everything-else-you-plug-in)).

## Radios that work

- **Meshtastic** nodes on USB: Heltec V3 and V4, Heltec Wireless Tracker and T114, LILYGO T-Beam, T-Echo, T-Deck and
  T3-S3, RAK WisBlock (4631), Station G2, SenseCAP T1000-E, and other boards running Meshtastic firmware.
- **MeshCore** companion radios on USB (the "USB" companion firmware).
- **USB LoRa sticks** that are a USB-to-SPI bridge (a CH341 in SPI mode, USB id `1a86:5512`): the **Elecrow
  MeshStick**, the **MeshToad**, the **Glytch Mesh Mod**, the RAK19714, FrameTastic and PiggyStick. See below.
- **meshtasticd** anywhere on your network (a Raspberry Pi with a LoRa hat, a Pineapple Pager with its Mesh Mod at
  `172.16.52.1`): add it on the **Radio** tab.

A new USB serial port is left to the GPS and to Quartermaster Nodes for a few seconds first. After that, if it is
free, Quartermaster asks whether a Meshtastic node or a MeshCore radio is there. A port where a GPS, a Quartermaster
Node or a Dragon Detector answered is never asked, and a LoRa radio is never offered for flashing on the Nodes page.
The radio shows on **Hardware** too, and a note pops up when it is plugged in or pulled out.

### USB LoRa sticks (MeshStick, MeshToad, Glytch Mesh Mod)

These sticks have no firmware of their own: the stick is a radio chip (an SX1262) behind a USB-to-SPI bridge.
Meshtastic's Linux service, **meshtasticd**, runs the radio, and Quartermaster talks to meshtasticd on its API port
(TCP 4403), just as it talks to a Meshtastic node over USB. Everything else (the map, the logs, messages, presets)
works the same.

When such a stick is plugged in, a note pops up and the **Radio** tab shows it. If meshtasticd is not running,
press **Set up meshtasticd**. It asks for your password, then:

1. installs meshtasticd from Meshtastic's own package repository if it is missing (openSUSE's build service for
   Debian 12 and 13, Parrot, Kali and Raspberry Pi OS; the `ppa:meshtastic/beta` archive on Ubuntu; the
   `@meshtastic/beta` COPR on Fedora),
2. turns on the stick's settings (`/etc/meshtasticd/config.d/`), keeping any radio settings already there,
3. reloads the USB permissions and starts the service,
4. adds a rule that starts meshtasticd again whenever the stick is plugged in. meshtasticd stops when no stick is
   there, and systemd gives up restarting it after five tries, so without the rule a stick plugged in later would
   need your password again.

Quartermaster connects by itself a few seconds later. The installer does the same when it finds a stick plugged in.
To do it by hand: `sudo bash ~/.local/share/quartermaster-desktop/app/qmdesk/assets/meshtasticd-setup.sh
lora-usb-meshstick-1262.yaml` (or `lora-usb-meshtoad-e22.yaml` for a MeshToad or a Glytch Mesh Mod).

A new stick has no region yet. Set it on the **Radio** tab before you send.

## Why a radio is not found

The **Radio** tab lists every USB serial port and what it is: a radio, the GPS, a Quartermaster Node, a port being
checked, one that did not answer as Meshtastic or MeshCore, or one that could not be opened. **Permission denied**
means your user is not in the `dialout` group yet: log out and back in once after installing (the installer adds
you), or run `sudo usermod -aG dialout $USER`. A port whose USB chip is from a maker LoRa boards rarely use is not
asked by itself: press **Ask it now** next to it.

The installer keeps ModemManager (the service for mobile broadband modems) from probing LoRa boards. Its probe
holds a newly plugged radio's port for up to half a minute.

A USB stick that meshtasticd runs shows on the **Radio** tab under the stick card, not in the port list. If
meshtasticd is running but the stick does not connect, the card says why: meshtasticd talks to one app at a time,
and a newer connection takes over from an older one. If another app (the Meshtastic CLI, a home automation
integration) keeps connecting to it, Quartermaster waits longer each time instead of taking it back, and the card
says so. `journalctl -u meshtasticd -b` shows meshtasticd's own log.

## Sending, and listening only

Quartermaster reads what the radio hears. It sends over the air only when you send a message, and changes the
radio's settings only when you press **Apply** on the **Radio** tab and confirm. The radio still does what its own
settings say: a Meshtastic node announces itself now and then unless its role is **CLIENT_MUTE** or its transmit is
off. The **Radio** tab says which. For a fully silent radio, untick **Transmit** on the **Radio** tab.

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

## Messages

![Messages](screenshots/lora-messages.png)

The **Messages** tab is a chat over the mesh. Pick a conversation at the top:

- **# LongFast**, **# Public** and the other channels of each radio plugged in. A Meshtastic radio's default channel
  takes its preset's name.
- **@ a node**, to message one node directly. Pick a node on the map or in the list and press **Message** in its
  details. A MeshCore radio sends only to its contacts: it adds a node once it hears the node's advert.

Write, then press **Enter** or **Send**. The counter shows how much room is left: 200 bytes on Meshtastic, 160 on
MeshCore (less your name on a channel). Each message you send says what became of it:

| Shown | Meaning |
|---|---|
| Sending… | handed to the radio |
| ✓ Sent | the radio sent it (all MeshCore says for a channel message) |
| ✓ Passed on by the mesh | a node passed your direct message on; waiting for it to arrive |
| ✓✓ Heard by the mesh | another node repeated your channel message |
| ✓✓ Delivered | the node you messaged acknowledged it |
| No reply yet | no acknowledgement in time; it may be out of reach |
| ✗ Not sent | with why: no route, duty cycle limit, the radio's queue was full, and so on |

Messages that arrive while you are on another page pop up as a note, and the tab shows how many are new. Your
conversations are kept in `~/.config/quartermaster-desktop/lora-messages.json`, readable by you only, and are
never uploaded.

## Radio settings

On the **Radio** tab, for a Meshtastic radio:

- **Region**: where you are. It sets the frequencies the radio may use by law. A radio with no region cannot send.
- **Preset**: LongFast (the default, what most meshes use), LongTurbo, LongModerate, LongSlow, MediumFast,
  MediumSlow, ShortFast, ShortSlow, ShortTurbo. Every node you want to talk to must be on the same preset.
- **Transmit**: on to send, off for a radio that only listens.

For a MeshCore radio: frequency, bandwidth, spreading factor and coding rate. Every radio in a MeshCore mesh uses
the same values.

**Apply** asks you to confirm, then sends the change to the radio, keeping every other setting it has. A Meshtastic
radio may restart to use it; Quartermaster reads the settings back by itself.

## The lists

- **Nodes**: name, network, role, signal, SNR, hops (direct means heard straight from the node), when it was last
  heard and how far away it says it is. Filter by network, search by name or id, and add the nodes the radio already
  had in its own list (dimmed, as they were not heard here).
- **Packets**: the latest packets as they arrive: who, what kind (position, node info, telemetry, text message,
  advert and so on), signal, SNR and hops. Click one to find its node.
- **Messages**: see above.
- **Radio**: the radio, its port, the region and preset or frequency it listens on, its firmware, its channels, its
  settings, USB LoRa sticks, every USB serial port and what it is, and meshtasticd on your network.

Nodes heard through the internet (MQTT) are left out, as the CardputerZero leaves them out.

## Logs

Each stretch of listening is written to the logs folder:

- `quartermaster_<time>.mesh.json.gz` and `.mesh.csv`: the nodes heard, in Quartermaster's mesh format. These are
  uploaded to WDGWars and Wardrift with your other logs.
- `quartermaster_<time>.lora.jsonl`: every packet, one per line (format `quartermaster-lora-1`): time, node, kind,
  signal, SNR, hops, where you were, and where the node said it was. **Message text is never in these logs**
  (they are uploaded), only that a text was sent.

During a wardrive the LoRa logs take the wardrive's name, so a drive's Wi-Fi, mesh and packet logs sit together.
Nothing is written until a packet is heard. If the power goes, the next start finishes the logs.
