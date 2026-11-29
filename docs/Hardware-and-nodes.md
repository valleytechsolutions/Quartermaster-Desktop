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
- **Aircraft radio**: RTL-SDR sticks, and whether a decoder (readsb or dump1090) is installed.
- **LoRa**: Meshtastic and MeshCore radios on USB, what they listen on, and how many nodes they heard. See
  [LoRa](LoRa.md).
- **ESP32 nodes**: boards plugged in, with a button to the Nodes page.

### When an adapter does not start

Some USB adapters need firmware or a driver that is not installed, or they start as a "CD drive" with the driver on
it. When an adapter has been plugged in for a few seconds and still has not started, the page shows it under **Needs
attention**, says why, and gives the command that fixes it, with a **Copy** button. For example, an RTL8812AU (ALFA
AWUS036ACH) without its firmware gets `sudo apt install firmware-realtek`.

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

Nodes running other wardriver firmware that speaks the node protocol can join too.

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
