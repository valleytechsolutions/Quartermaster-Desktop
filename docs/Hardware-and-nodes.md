# Hardware and nodes

## Plug it in, it is used

![Hardware](screenshots/hardware.png)

The app looks at what is plugged in every few seconds. Plug in a Wi-Fi adapter, a Bluetooth dongle, a GPS, an
RTL-SDR stick or an ESP32 board, even in the middle of a drive, and a message at the bottom says it was found. It is
used straight away, with no setting to change. Unplugging something says so too.

The **Hardware** page shows:

- **Wi-Fi**: every adapter, with its bands (2.4, 5 and 6 GHz), chipset, USB id, whether it can listen for Deep scan,
  and what it is doing now.
- **GPS**: the fix and every port that looks like a GPS.
- **Bluetooth**: every radio, built-in or USB.
- **Aircraft radio**: RTL-SDR sticks, and whether a decoder (readsb or dump1090) is installed. The
  [Stick](RTL-SDR.md#stick) tab of the RTL-SDR page checks a stick and holds its settings.
- **LoRa**: Meshtastic and MeshCore radios on USB, what they listen on, and how many nodes they heard. See
  [LoRa](LoRa.md).
- **ESP32 nodes**: boards plugged in, with a button to the Nodes page.

A USB Meshtastic node can supply its own GPS through an explicit Settings choice.
See [Meshtastic GPS](Meshtastic-GPS.md) for the required update interval and port reservation.

### Linux Bluetooth recovery

Each Bluetooth controller has independent discovery ownership and reception health. If fresh results stop for
60 seconds, the app can renew its own discovery session, with a five-minute cooldown and at most three quiet
renewals per controller session. Reconnects retain that budget. Stopped or replaced controllers cannot accept
late results from an old connection, and a failing receiver does not suppress healthy receivers.

Recovery is bounded; it is not a guarantee that a driver or disconnected adapter can be repaired in software.
Check Hardware if reception remains absent. Windows continues to use its existing Bluetooth backend.

### When an adapter does not start

Some USB adapters need firmware or a driver that is not installed, or they start as a "CD drive" with the driver on
it. When an adapter has been plugged in for a few seconds and still has not started, the page shows it under **Needs
attention**, says why, and gives the command that fixes it, with a **Copy** button. For example, an RTL8812AU (ALFA
AWUS036ACH) without its firmware gets `sudo apt install firmware-realtek` (`sudo dnf install realtek-firmware` on Fedora).

On Windows, the page names a known USB Wi-Fi adapter that Windows has no driver for. Install the maker's Windows driver
and plug the adapter in again. Windows cannot scan with it, in any app, until then.

## Quartermaster Nodes

![Nodes](screenshots/nodes.png)

Nodes are ESP32 boards running the Quartermaster Node firmware. They scan beside your adapters, on channels of their
own, so together you miss less. The ESP32-C5 hears 2.4 and 5 GHz; the C3, C6 and S3 hear 2.4 GHz.

### Add a node over USB

1. Plug the board in. It shows in the list as **New**.
2. Pick it and press **Add this node**. Give it a name if you like.

Then pick a node to:

- rename it;
- turn its Bluetooth scanning on or off;
- choose its status light (the list knows the light of each common board);
- **Identify** it, which blinks its light so you can tell boards apart;
- make it the **hub** for wireless nodes;
- update its firmware, or remove it.

### Wireless nodes

One node plugged in can be the hub for others that run on a battery or USB power anywhere in the car.

1. Pick the plugged-in node and turn on **Hub**.
2. Press **Open pairing**. Power on the wireless node.
3. It shows under **Add a wireless node**. Double-click it to add it.

How it works, in short:

- The nodes talk to the hub over **ESP-NOW**, the ESP32's own radio link, so they need no Wi-Fi network and no
  cable. Only the hub is plugged in. Up to 17 wireless nodes can join one hub, and a node out of the hub's reach
  is relayed by one that is in reach, up to three hops.
- The app shares the channels out between the nodes, so each one sweeps its own part of the bands. A channel goes
  to one node; with three nodes or more the three busiest (1, 6 and 11) go to two. Dual-band boards (ESP32-C5) are
  given 5 GHz first.
- **The hub does not scan.** It stays on one channel to hear its nodes, which is why its row says *hub* and shows no
  channels. Use your spare board for it.
- Every sighting comes with its age, so the app puts it at the place you were when the node heard it, not where you
  are when it arrives.
- The link to a Quartermaster node is encrypted with a key of your own that the app makes the first time. A
  stranger's node cannot join: you open pairing and you pick the node.

**Other wardriver nodes.** Nodes of the ESP32 Dual Band Wardriver (C5 Wardriver, in node mode with its encryption
off) and Piglet nodes can join the same hub: open pairing and double-click them like any other. To make such a
node talk to your hub only, pick the hub and press **Copy** next to **Hub address**, then enter that address as
the node's Core MAC (C5 Wardriver firmware 2.4 or later has that setting; 2.3 does not). Their link is not
encrypted: they send in the clear, and a node not bound to a hub sends to every hub in reach.

These nodes report Wi-Fi networks. A C5 Wardriver node also reports the addresses of Bluetooth devices, with no
names or services; a Piglet node reports no Bluetooth. So Bluetooth alerts (trackers, Flock batteries, adult devices) never
come from them, but for an address you put in My alerts. A Quartermaster node sends Bluetooth names and maker
numbers; alerts that need a service or the maker's data need a Bluetooth adapter on the computer itself.

### Flash a board

**Flash a board** lists every node plugged in and every ESP32 board on USB that has no node firmware yet. Pick one and
press **Flash the selected board**. The firmware that came with the app is written, with a progress bar, and the board
comes back as a node.

- Flashing restarts the board, so stop the wardrive and Recon first. The button says so.
- A node on older firmware shows **Old firmware**, with an **Update to** button (for example **Update to 1.2.0**).
- If a new board does not answer, put it in download mode and try again:
  - XIAO: hold BOOT while you plug it in.
  - Stamp-C5: hold G28 to GND while you plug it in.
  - DevKit: hold BOOT and press RESET.

## Be a 6 GHz node for a Biscuit or a Dual Band Wardriver

![The two 6 GHz node modes on the Nodes page](screenshots/node-mode.png)

Most other wardrivers cannot hear 6 GHz. On Linux this computer can scan it for them: the other device runs the
wardrive and logs everything with its own GPS, and Quartermaster sends it the 6 GHz networks. Both modes do what the
[Biscuit node](https://github.com/valleytechsolutions/Quartermaster/blob/main/docs/guide/biscuit.md) and the
[JCMK node](https://github.com/valleytechsolutions/Quartermaster/blob/main/docs/guide/jcmk.md) of Quartermaster on the
CardputerZero and the Raspberry Pi do, through the same radio helper.

You need a USB Wi-Fi adapter with an **MT7921AU or MT7925U** chip, such as the ALFA AWUS036AXM, that is not connected to
a network, and a Wi-Fi country that allows 6 GHz. Windows cannot run these modes.

**Biscuit, Biscuit Pro or Biscuit Ultra** (firmware v1.7.0 or newer):

1. Set the Biscuit to **Extended** node mode. Secure mode takes no Pager nodes.
2. Open **Nodes** and press **Start node** under **Biscuit node**. It says **Waiting**.
3. Search for nodes in the Biscuit manager app and add this one. It shows as a Pager. The card says **Joined**.
4. Start a wardrive on the Biscuit. The card says **Scanning** and counts what was heard and sent.

The Biscuit knows the node as `Pager:v1.1.0`, the tested name. **Add QUARTERMASTER to its name** puts that word after it;
take it off again if your Biscuit does not find the node.

**JustCallMeKoko's ESP32 Dual Band Wardriver** (firmware v2.4.1 or newer):

1. Set it to **Core** mode with **ESP-NOW encryption off**.
2. Press **Start node** under **JCMK node**. The cores that answer are listed with their signal.
3. Pick yours and press **Pair**. The app keeps it, and every later start joins it. **Pick another core** forgets it.
4. The core lists this computer as **6G EXT**. Start the wardrive on it.

One node mode runs at a time. A wardrive and Recon wait while one runs, since it uses the adapter for 6 GHz only. It goes
on while you look at other pages, and **Stop node** gives the adapter back.

| The card says | What to do |
| --- | --- |
| Waiting | The Biscuit has not added this node yet, or the core does not answer. Check its mode and keep it near. |
| Secure mode | Set the Biscuit to Extended node mode. |
| Old firmware | Update the Biscuit to v1.7.0 or newer. |
| Encryption on | Turn ESP-NOW encryption off on the core. |
| Not confirmed | The core confirms nothing it gets. Turn its encryption off, or update it to v2.4.1 or newer. |
| Adapter ACK unavailable | The driver cannot acknowledge radio frames. The node goes on without it. |
| No recent core reply | Nothing came back for ten seconds. Move closer. |
| Linux has disabled 6 GHz on the USB adapter | Pick your country under **Settings**. |

Linux can change the Wi-Fi country when the network that announced it is out of reach. The app puts back the one the node
started with, so 6 GHz stays on for the whole run.

The Biscuit mode follows the Pager node by GSHD and [CodeHedge](https://github.com/CodeHedge), and the JCMK mode follows
[justcallmekoko](https://github.com/justcallmekoko)'s own Pager node. The logos belong to
[BiscuitShop](https://biscuitshop.us) and justcallmekoko.
