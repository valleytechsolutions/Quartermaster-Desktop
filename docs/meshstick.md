# USB LoRa sticks and companion hosts

An Elecrow MeshStick is a CH341 USB-to-SPI bridge attached to an SX1262 radio.
It is different from a USB serial Meshtastic or MeshCore companion: the host
computer runs the radio stack. Quartermaster identifies the `1a86:5512` bridge
through Windows Plug and Play, including devices that report Code 28. Generic
CH341 identities remain labelled as generic bridges unless their product name
identifies the board.

## Desktop connection routes

| Desktop platform | USB serial companion | MeshStick / USB-to-SPI host |
| --- | --- | --- |
| Windows | Meshtastic and MeshCore companions on Windows COM ports | MeshtasticD in WSL 2 with USBIP, or a separate compatible host; connect over TCP |
| Linux | USB serial companions on `/dev/ttyACM*` or `/dev/ttyUSB*` | Native MeshtasticD; the Radio tab can run the supported Linux setup helper |
| macOS | USB serial companions on `/dev/cu.*`, enumerated through pySerial | Native MeshtasticD through Homebrew, or a separate compatible host; connect over TCP |

The client message protocol is the same on each platform. Serial discovery
preserves GPS selections, existing GPS/node/firmware port reservations and
ADSBee identity exclusions. Unknown or built-in serial devices are not
automatically treated as LoRa radios. A CH341 USB-to-SPI bridge is not a serial
companion and is not opened as one.

These are connection routes, not a claim that every Desktop backend or packaged
download supports every operating system. Desktop's current release packaging
has Windows and Linux routes; macOS client discovery and guidance require
separate macOS build and physical-device acceptance.

## Windows and Meshtastic

The supported bridge architecture uses meshtasticd in WSL 2 with USBIP
passthrough, or meshtasticd on another Linux computer. The upstream guide lists
the WSL/kernel and usbipd requirements and explains attaching the selected USB
device. USB attachment must be restored after unplugging or rebooting. See the
[official Meshtastic WSL guide](https://meshtastic.org/docs/development/reference/md_wsl/).

Once the service is configured, open **LoRa → Radio → Companion hosts** and add
its address, for example `192.168.1.20:4403`. A local service on
`127.0.0.1:4403` is checked automatically. The bundled WSL bridge binds only to
localhost; diagnose localhost forwarding if that connection is unavailable.
Separately configured remote hosts use their own address. The Radio tab reports connection errors and waits
longer after repeated connection drops, rather than competing with another
client for the same service.

Windows Code 28 means no native driver is installed; it does not establish that
USBIP passthrough is unavailable. A COM-port driver does not provide the missing
radio stack. Quartermaster's Windows setup dialog provides bridge guidance; it
does not run the Linux installer, replace drivers, install WSL or restart Windows.

## macOS and Meshtastic

Upstream MeshtasticD now provides a native Homebrew package for macOS 15 and 26.
Its macOS feature table supports USB radios, while direct GPIO/SPI radio
interfaces, MUI and the web interface are not supported by that package. Use
the current [official macOS installation guide](https://meshtastic.org/docs/meshtasticd/installation/macos/)
for its installation commands and configuration paths.

The Radio tab's **macOS host guide** opens information only. Quartermaster does
not invoke `pkexec`, `systemctl`, its Linux setup script or Homebrew on macOS.
Configure the USB radio in MeshtasticD first; Quartermaster then checks its
local companion API at `127.0.0.1:4403` automatically. Another host or port can
be added in **Companion hosts**. The macOS client does not currently provide
CH341 USB-to-SPI inventory, so the host guide does not claim that a stick was
detected. A successfully connected companion is shown as connected.

## Sending and receiving

For Meshtastic, match the other radio's region, preset and channel. In
**LoRa → Radio**, select the companion, enable **Transmit**, and apply the
change. Wait for the radio's settings to be read back after any reconnect.
With custom modulation, **Custom (keep current)** preserves it when applying
only a transmit or region change; selecting a named preset explicitly replaces
the custom modulation.

In **Messages**, choose a channel or direct conversation, enter text and use
**Send** or **Enter**. Turning transmit off keeps received text visible while
disabling outgoing text. Delivery labels distinguish an acknowledged result
from an uncertain outcome: disconnecting a USB or TCP companion before its
acknowledgement means **Delivery unconfirmed**, not proof that nothing was sent.
**Failed** includes the reported error; some errors arrive after transmission.

## MeshCore companion hosts

Select **MeshCore** in **Companion hosts** and enter the host address for a
MeshCore companion frame server. The default port is 5000. This uses the existing MeshCore contacts,
channels, messages and delivery reporting. Ordinary `host:port` entries continue
to use Meshtastic; the app does not try both protocols against an unknown service.

Choose **MeshCore (receive only)** for a host that is not enabled for sending,
including the initial local WSL bridge. This blocks outgoing messages, adverts
and companion-setting changes in the command queue as well as in the message UI.
The saved form is `meshcore-listen://host:5000`; an enabled connection uses
`meshcore://host:5000`. Changing the selection replaces the old connection, so
two clients do not compete for the same host. The host still controls its own
transmission policy; a normal connection does not override a host refusal.

openHop's `CompanionFrameServer` exposes the MeshCore companion framing over TCP.
It is separate from a raw modem, KISS endpoint or web dashboard. Configure the
underlying radio in the host service. A shared openHop bridge can acknowledge
radio-setting commands without changing its radio, so Quartermaster displays
these settings without offering to retune them through a TCP companion. See the
[openHop companion frame server reference](https://docs.openhop.dev/projects/openhop-core/companion-frame-server/).

Use a trusted local or private connection. The companion framing does not itself
add network authentication or transport encryption. A single radio is owned by
one host stack at a time; connecting a second app or switching between
Meshtastic and MeshCore does not provide simultaneous independent RF reception.

## Validation boundary

The discovery and connection tests use synthetic Plug and Play records and
pySerial records, offscreen controls, and loopback companion servers. They cover
missing drivers, serial reservations, custom-preset preservation, platform-specific
guidance, explicit protocols, fragmented replies, message flow, reconnect backoff and shutdown. They do not
establish a working physical USBIP attachment, regional RF configuration or
over-the-air delivery. Those require the selected host bridge and actual radio.
