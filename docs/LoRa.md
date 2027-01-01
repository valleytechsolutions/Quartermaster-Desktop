# LoRa

![LoRa](screenshots/lora.png)

Plug a LoRa radio into a USB port and the **LoRa** page fills itself: every Meshtastic and MeshCore node it hears,
on the map and in a list, with every packet logged. Chat over the mesh from the **Messages** tab, where you also set
your name, short name, region and preset, and add or share channels. With a **LoRaPipe** radio, the **Capture** tab
captures raw LoRa the way Kismet's lorapipe source does: every frame on a channel, not only those for you, hopping
across every Meshtastic and MeshCore channel of your region, decoded with every key you hold and saved as a PCAP for
Wireshark. While you wardrive, the nodes are drawn on
the Wardrive map too, with a LoRa bar of what is heard (see [Wardrive](Wardrive.md#everything-else-you-plug-in)).

## Radios that work

- **Meshtastic** nodes on USB: Heltec V3 and V4, Heltec Wireless Tracker and T114, LILYGO T-Beam, T-Echo, T-Deck and
  T3-S3, RAK WisBlock (4631), Station G2, SenseCAP T1000-E, and other boards running Meshtastic firmware.
- **MeshCore** companion radios on USB (the "USB" companion firmware). Newer firmware also passes on every raw frame
  it hears, which is decoded here with your keys like a LoRaPipe radio's.
- **LoRaPipe** radios: any of those boards flashed with LoRaPipe, the sniffer firmware Kismet captures with. See
  [Raw capture](#raw-capture-lorapipe) below.
- **USB LoRa sticks** that are a USB-to-SPI bridge (a CH341 in SPI mode, USB id `1a86:5512`): the **Elecrow
  MeshStick**, the **MeshToad**, the **Glytch Mesh Mod**, the RAK19714, FrameTastic and PiggyStick. See below.
- **meshtasticd** anywhere on your network (a Raspberry Pi with a LoRa hat, a Pineapple Pager with its Mesh Mod at
  `172.16.52.1`): add it on the **Radio** tab.
- **MeshCore companion TCP** hosts: add `meshcore://host:port` on the **Radio** tab. This requires a companion
  frame server, such as openHop's companion service; raw modem and web API endpoints use different protocols.

A new USB serial port is left to the GPS and to Quartermaster Nodes for a few seconds first. After that, if it is
free, Quartermaster asks whether a Meshtastic node or a MeshCore radio is there. A port where a GPS, a Quartermaster
Node or a Dragon Detector answered is never asked, and a LoRa radio is never offered for flashing on the Nodes page.
The radio shows on **Hardware** too, and a note pops up when it is plugged in or pulled out.

### USB LoRa sticks (MeshStick, MeshToad, Glytch Mesh Mod)

USB serial companions use COM ports on Windows, USB tty devices on Linux and
callout (`/dev/cu.*`) devices on macOS. The same message controls work through
serial or an explicitly configured companion TCP host. See the
[platform connection routes](meshstick.md#desktop-connection-routes) for host
requirements and the separate macOS validation boundary.

On Windows, the Radio tab detects the USB-SPI bridge and explains its host requirement, including Code 28 when
there is no native driver. It provides a bridge guide instead of running the Linux installer. Use meshtasticd
in WSL 2 with USBIP passthrough or on another host. See [USB LoRa sticks and companion setup](meshstick.md)
for the connection formats, MeshCore boundary and validation limits.

These sticks have no firmware of their own: the stick is a radio chip (an SX1262) behind a USB-to-SPI bridge.
Meshtastic's host service, **meshtasticd**, runs the radio, and Quartermaster talks to meshtasticd on its API port
(TCP 4403), just as it talks to a Meshtastic node over USB. Everything else (the map, the logs, messages, presets)
works the same.

On macOS, use the Radio tab's **macOS host guide** for MeshtasticD's native
Homebrew USB-radio package. This is an information-only guide; it does not run
the Linux setup helper. Configure the host, then connect to its companion API.
The installation steps below apply to Linux.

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

The **Messages** tab has three parts: **Chats**, **You** and **Channels**. Nothing in it opens a window of its own:
anything that changes your radio asks once, on the button you pressed (**Apply** turns into **Apply: the radio may
restart**; press it again within a few seconds).

### Chats

Every conversation, newest first, with who said what last and how many you have not read:

- **Channels**: **# LongFast**, **# Public**, **#wardrive** and the other channels of each radio plugged in. A
  Meshtastic radio's default channel takes its preset's name.
- **Direct**: **@ a node**, to message one node. Pick a node on the map or in the list and press **Message** in its
  details, or right-click someone's message on a channel and pick **Message … directly**. A MeshCore radio sends only
  to nodes whose key it has: it learns a node's key from its advert.
- **Overheard (listen only)**: channels a LoRaPipe radio heard and you hold the key to. You can read them; to talk
  on one, add it to your Meshtastic or MeshCore radio under **Channels**. A message repeated by several nodes shows
  once.

**Find a chat** searches names and what was said. On a narrow screen the chat opens over the list, with **‹ Chats**
to go back; with room, they sit side by side. Right-click a message to copy it, copy who sent it, or send one of
yours again if it did not get through. **Delete** removes a direct or overheard chat from this computer.

Write, then press **Enter** or **Send**. The counter shows how much room is left: 200 bytes on Meshtastic, 160 on
MeshCore (less your name on a channel). Each message you send says what became of it:

| Shown | Meaning |
|---|---|
| Sending… | handed to the radio |
| ✓ Sent | the radio sent it (all MeshCore says for a channel message) |
| ✓ Passed on by the mesh | a node passed your direct message on; waiting for it to arrive |
| ✓✓ Heard by the mesh | another node repeated your channel message |
| ✓✓ Delivered | the node you messaged acknowledged it |
| Delivery unconfirmed | no acknowledgement in time, or the serial/TCP connection closed before confirmation; the message may have arrived |
| ✗ Failed | the operation failed, with its reported reason; an error can arrive after transmission |

Messages that arrive while you are on another page pop up as a note, and the tab shows how many are new. Your
conversations are kept in `~/.config/quartermaster-desktop/lora-messages.json`, readable by you only, and are
never uploaded.

### You

How the mesh knows you, on each radio plugged in:

- **Meshtastic**: your **name** (up to 39 bytes, what every Meshtastic app shows) and **short name** (up to 4
  letters, or an emoji, on maps and node screens). **Save name** puts them on the radio, which tells the mesh the next
  time it announces itself. Below them, **region**, **preset** and **transmit** (see [Radio settings](#radio-settings)).
- **MeshCore**: your **name** (up to 31 bytes, also put before your channel messages). **Save name** puts it on the
  radio and sends an advert, so nodes in reach learn it. **Announce me** sends an advert when you ask (MeshCore nodes
  can only message you once they have heard one). **Preset** picks one of the MeshCore apps' regional presets (US
  Narrow, EU Narrow, ANZ and the rest); every radio in a MeshCore mesh must use the same.

### Channels

Each radio's channels, how private each one is (the **default key** or MeshCore's **public key** that anyone can
read, a **#hashtag** channel anyone who knows the name can read, or a **private key**), **Chat** to open it, **Copy
key** to share it, and **Remove** (asks once, in the list; the first channel stays). To add one, give its name
exactly as the others have it, capitals too, and its key:

- Meshtastic: the **default key**, a **new random key** (AES-128 or AES-256, made on this computer), or **a key you
  were given** (base64, as the apps share it).
- MeshCore: a **#hashtag channel** (its key comes from its name, as the MeshCore apps make them: `#wardrive`,
  `#test`), a **new random key**, or **a key you were given**.

It goes in the radio's first free slot. Copy a new key right away and share it only with the people who should read
the channel. Keys stay on the radio and on this computer; they are never written to a log.

## Raw capture (LoRaPipe)

A Meshtastic node or MeshCore companion only passes on what is for you. **LoRaPipe** (krak3n77's sniffer firmware,
built on MeshCore's radio code, the one Kismet's `lorapipe` data source uses) passes on every frame it demodulates on
a channel. Flash it onto a Heltec V3 or V4, RAK4631, T-Beam or Station G2 (from the MeshCore web flasher or
DataParty's MeshTNC releases), plug it in, and it is found by itself. It never transmits: Quartermaster only ever
sends it `ver`, `rxlog on`/`off` and receive settings that lapse by themselves after five minutes.

### The Capture tab

![Capture](screenshots/lora-capture.png)

- **Listening now**: the channel and its settings, when it hops next (◀ ▶ hop by hand), and the last two minutes of
  packets, a bar a second, coloured by the strongest signal, paler for the part that did not decode.
- **Where to listen**: your **region** (first guessed from your country), then the **mode**: **Hop every channel**
  (Kismet's list: every Meshtastic preset at its default slot and the MeshCore apps' presets), **Hop Meshtastic
  presets**, **Hop MeshCore presets**, or **Stay on one channel**. **Hop** sets how long it listens on each (30 s by
  default, as Kismet; changing channel takes about 2 s). Channels that differ only in coding rate hear the same
  frames, so they are listened to once. Kismet's channel names and raw settings work too: type
  `meshtastic-US-LONG_FAST`, `LongFast`, `906.875-250-11-5-2b` (MHz-kHz-SF-CR-sync word) or
  `meshcore-910.525-62.5-7-5` and press **Listen**.
- **Channels heard**: each channel's packets, how many decoded, its best signal and when it was last heard, so you
  see which presets the people around you use.
- **Channel keys**: frames on these channels are decoded too, besides each preset's default channel, MeshCore's
  Public channel and the channels of every radio plugged in. Add a Meshtastic or MeshCore channel with its key, or a
  MeshCore **#hashtag** by its name. Keys are kept in your settings and never shown again or logged.
- **Capture files**: what is being written now, and **Export CSV + KML**: `nodes.csv` (every node with its names,
  role, hardware, firmware, best signal, where it says it is and where you heard it best), `packets.csv` (every packet
  of this run) and `nodes.kml` for Google Earth, in `lora-exports` in the logs folder.

A MeshCore advert whose signature does not match its key (someone sending in another node's name; Kismet's
`MESHCOREBADSIG` alert) pops up in red and is counted.

## Radio settings

On the **You** part of **Messages**, or the **Radio** tab, for a Meshtastic radio:

- **Region**: where you are. It sets the frequencies the radio may use by law. A radio with no region cannot send.
- **Preset**: LongFast (the default, what most meshes use), LongTurbo, LongModerate, LongSlow, MediumFast,
  MediumSlow, ShortFast, ShortSlow, ShortTurbo. Every node you want to talk to must be on the same preset.
- **Transmit**: on to send, off for a radio that only listens.

For a MeshCore radio: frequency, bandwidth, spreading factor and coding rate. Every radio in a MeshCore mesh uses
the same values.

**Apply** asks you to confirm on the button itself, then sends the change to the radio, keeping every other setting it has. A Meshtastic
radio may restart to use it; Quartermaster reads the settings back by itself.

## The lists

- **Nodes**: name, network, role, signal, SNR, hops (direct means heard straight from the node), when it was last
  heard and how far away it says it is. Filter by network, search by name or id, and add the nodes the radio already
  had in its own list (dimmed, as they were not heard here).
- **Packets**: the latest packets as they arrive: who, what kind (position, node info, telemetry, text message,
  advert and so on), signal, SNR, hops and channel. Show one network, only decoded or undecoded packets, messages,
  positions, node info, telemetry, adverts or routing, or find by name, id or channel. Click one to open it in the
  inspector below the list: when and how strong, the channel and radio settings it came in on, every field the
  decoder read (as LORA Tunnel shows them), and the frame's bytes. It also finds its node on the map.
- **Node details** (click a node): its id, role and hardware, how often and how well it was heard, where it says it
  is, battery and every telemetry reading (channel use, airtime, uptime, weather and air sensors), its firmware,
  region and preset when it sent a map report, the nodes it says it hears directly, and how many packets a MeshCore
  repeater passed on to you.
- **Messages** and **Capture**: see above.
- **Radio**: the radio, its port, the region and preset or frequency it listens on, its firmware, its channels, its
  settings, USB LoRa sticks, every USB serial port and what it is, and meshtasticd on your network.

Nodes heard through the internet (MQTT) are left out, as the CardputerZero leaves them out.

## Logs

Each stretch of listening is written to the logs folder:

- `quartermaster_<time>.mesh.json.gz` and `.mesh.csv`: the nodes heard, in Quartermaster's mesh format. These are
  uploaded to WDGWars and Wardrift with your other logs.
- `quartermaster_<time>.lora.jsonl`: every packet, one per line (format `quartermaster-lora-1`): time, node, kind,
  signal, SNR, hops, where you were, and where the node said it was; for a raw frame also the channel, frequency,
  whether it decoded and its size. **Message text and keys are never in these logs** (they are uploaded), only that
  a text was sent.
- `quartermaster_<time>.lora.pcap`: every raw frame (from a LoRaPipe radio or a MeshCore companion that passes them
  on), in LoRaTAP with the frequency, bandwidth, spreading factor, coding rate, sync word, signal and SNR of each.
  Open it in Wireshark. Deleting the packet log on the **Logs** page deletes it too.

During a wardrive the LoRa logs take the wardrive's name, so a drive's Wi-Fi, mesh and packet logs sit together.
Without a wardrive a new set of files starts every hour, so nodes are uploaded while you keep listening. **Save now**
under the lists does it at once. The line beside it says how many nodes the current file holds.
WDGWars puts a node on its map where the node says it is, so it gets only nodes that sent their position. Wardrift gets
every node.
Nothing is written until a packet is heard. If the power goes, the next start finishes the logs.
