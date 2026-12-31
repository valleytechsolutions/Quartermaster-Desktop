# MeshStick on Windows through a local Linux bridge

Elecrow MeshStick is a USB-to-SPI SX1262 radio. Its CH341 `1a86:5512` interface
does not supply a Meshtastic or MeshCore serial companion API. A Linux host runs
the protocol and owns the radio; Quartermaster Desktop connects to that host.
Meshtastic documents this USB bridge and Docker deployment directly.
[Meshtastic usage](https://meshtastic.org/docs/meshtasticd/usage/)

The optional setup in `tools/setup-mesh-bridge.sh` prepares a local WSL2 bridge.
**Preparation and image building do not start a radio.** The initial configuration
has `hardware_reviewed=false`, `region=UNSET`, and `tx_enabled=false`. There is no
automatic startup, restart policy, firmware flashing, driver replacement, or
Windows restart command in this bundle.

## Before installing

This optional host setup is separate from extracting the Windows ZIP. Use it
for the USB-to-SPI MeshStick, not an ordinary serial companion node.

| Component | Where it runs | Supplied by Desktop? |
| --- | --- | --- |
| LoRa client and message journal | Windows Desktop application | Yes, in the Windows ZIP. |
| WSL 2 and Debian/Ubuntu distro | Windows / local Linux environment | No; install using Microsoft's instructions. |
| usbipd-win | Windows USB attachment service | No; attach only the selected stick to WSL. |
| Docker Engine 28+ and Python 3 / `psmisc` | Inside that WSL distro | No; Docker Desktop is not needed. |
| Bridge controller and build definitions | `tools/` in the Desktop source checkout/archive | Included in source, not the executable's `_internal` folder. |
| MeshtasticD / OpenHop host stack | Selected local bridge container | Downloaded/built by the explicit bridge build step. |
| Antenna, region and peer channel settings | Radio and private bridge configuration | Supplied and verified by the operator. |

Use a dedicated WSL2 Debian/Ubuntu distro with a working Linux kernel, systemd,
USBIP passthrough, and Docker Engine **28.0.0 or newer installed inside the distro**.
Docker Desktop is not required. Install Python3 and `psmisc` (`fuser`) there too.
The Windows WSL features, distro installation, USBIP driver/attachment, and any
required restart are separate operations. Ask before restarting Windows.

Follow the official instructions for
[WSL USB attachment](https://learn.microsoft.com/windows/wsl/connect-usb) and
[Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/) or
[Debian](https://docs.docker.com/engine/install/debian/). Do not attach unrelated
USB devices. Stop any existing native `meshtasticd`, OpenHop, or other owner of
this same MeshStick before starting the managed bridge.

Microsoft's USBIP sequence is: identify the device with `usbipd list`, share its
selected BUSID with `usbipd bind --busid <BUSID>` from an administrator PowerShell,
then attach it with `usbipd attach --wsl --busid <BUSID>`. Verify that it appears
inside WSL before starting the host. It is unavailable to Windows while attached
to WSL. If installing usbipd with winget, use Microsoft's documented interactive
installation so a required restart is presented to you. See the
[official USB attachment guide](https://learn.microsoft.com/windows/wsl/connect-usb).

Keep the WSL session open while using the radio. Systemd services alone do not
keep a WSL instance alive; closing its last active session can stop Docker and
disconnect USB passthrough. After that happens, reattach the selected stick and
start the bridge again. Saved node and radio preferences remain on disk.
[Microsoft's WSL systemd lifecycle notes](https://learn.microsoft.com/windows/wsl/systemd)

Docker28 is a minimum because older releases could expose a localhost-published
port to machines on the same L2 network. The controller rejects older engines.
[Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

## Prepare and validate without RF

Run these inside WSL from this repository. The first command only creates a
private configuration directory; it does not need Docker or administrator access.
The default directory is `~/.local/share/quartermaster-mesh-bridge`. Use one
consistent `--directory` when later running Docker commands with `sudo`.

```bash
bash tools/setup-mesh-bridge.sh prepare --directory "$HOME/.local/share/quartermaster-mesh-bridge"
bash tools/setup-mesh-bridge.sh plan meshcore --directory "$HOME/.local/share/quartermaster-mesh-bridge"

# After Docker Engine is installed and started deliberately:
sudo bash tools/setup-mesh-bridge.sh check
sudo bash tools/setup-mesh-bridge.sh build
sudo bash tools/setup-mesh-bridge.sh start meshcore --directory "$HOME/.local/share/quartermaster-mesh-bridge"
sudo bash tools/setup-mesh-bridge.sh status
sudo docker --host unix:///var/run/docker.sock logs --tail 40 quartermaster-mesh-radio
```

Omitting `--hardware` always selects **simulation with no USB device mapping**.
Simulation verifies the companion API and identity lifecycle, and produces no
received nodes or RF acceptance evidence. It uses separate state directories
from physical operation. Close Desktop's LoRa connection while checking or
initializing a service because each upstream companion API supports one client.

To validate Meshtastic instead, stop/switch the current managed owner:

```bash
sudo bash tools/setup-mesh-bridge.sh switch meshtastic --directory "$HOME/.local/share/quartermaster-mesh-bridge"
sudo bash tools/setup-mesh-bridge.sh stop
```

Building downloads the pinned upstream images and packages; it can take several
minutes. The exact base-image manifests, OpenHop commit, Python API version,
profile sources, and attribution are listed in
[the source baseline](../tools/mesh_bridge/SOURCES.md). Transitive dependencies
are resolved at build time; save the resulting local image IDs with validation.

## Desktop connection

First confirm that the selected bridge is running, then open **LoRa → Radio →
Companion hosts** in Desktop. Add the matching protocol and endpoint below.
A listening TCP port alone is not a radio or message-delivery test.

| Selected service | Desktop setting | Endpoint |
| --- | --- | --- |
| Meshtastic | Meshtastic TCP companion | `127.0.0.1:4403` |
| OpenHop, default configuration | MeshCore (receive only) | `127.0.0.1:5000` |
| OpenHop, explicitly enabled transmission | MeshCore TCP companion | `127.0.0.1:5000` |

The receive-only MeshCore selection is saved internally as
`meshcore-listen://127.0.0.1:5000`. It is the standard MeshCore companion framing
(`<` / `>` with a two-byte little-endian length), supplied by OpenHop's official
`CompanionFrameServer`. It is **not** the raw OpenHop modem TCP endpoint.
[CompanionFrameServer](https://docs.openhop.dev/projects/openhop-core/companion-frame-server/)

Only the selected protocol is active. Both protocols use one fixed container
name, serialized switch operations, an external USB-owner check, and the exact
USB bus/device path. `switch` waits for the previous owner to stop before starting
the next. The controller never stops an unrelated container using its name.
Do not bypass it by manually launching additional radio containers or native
services; an advisory controller lock cannot govern unrelated software.

The containers use a dedicated Docker bridge and publish only
`127.0.0.1:4403` or `127.0.0.1:5000` on the Linux host. A wildcard bind **inside**
the container is required for Docker forwarding; no host wildcard,
host networking, privileged container, full USB-bus mount, router forwarding,
Windows `portproxy`, or LAN/public listener is created. The controller always
uses the local Linux Docker Unix socket, independent of your Docker context.
Docker's `--internal` network mode suppresses these published ports on the tested
Docker29 engine, so this bridge uses normal NAT with explicit loopback publishing.
The companion API is local; container outbound networking is not an isolation
boundary. No MQTT/cloud relay is enabled by this setup.

Windows localhost-to-WSL forwarding must be verified on this PC. If Windows
cannot reach the loopback endpoint, stop and diagnose WSL networking; do not
solve it by binding to `0.0.0.0` or opening the API to the LAN. These companion
APIs have no application authentication, so local processes still have access.

## Physical receive-only operation, after review

Keep the correct antenna attached. Read the stick's current USB bus/device path
with `lsusb -d 1a86:5512`. Edit `bridge.json` privately:

1. Set `usb_device` to the exact `/dev/bus/usb/BBB/DDD` path; it can change after
   reattachment. Set `usb_serial` when the stick exposes one.
2. Confirm the Elecrow MeshStick board revision/profile and antenna band, then
   set `hardware_reviewed=true`. The controller accepts a `MESHSTICK` product
   descriptor. For an identified Elecrow stick with a blank product descriptor,
   also set `board_profile` to `elecrow-meshstick-sx1262` and pin its exact
   nonempty `usb_serial`. A generic CH341 identity alone is insufficient.
3. Set `region` to the correct Meshtastic region enum for your location. For
   MeshCore, also enter the locally agreed frequency in Hz, bandwidth in Hz,
   spreading factor, coding rate, and preamble length. There is deliberately no
   guessed US/EU preset. Bounds checks do not prove regional compliance.
4. Keep `tx_enabled=false`. Then explicitly request a physical start:

```bash
sudo bash tools/setup-mesh-bridge.sh switch meshcore --hardware --directory "$HOME/.local/share/quartermaster-mesh-bridge"
# Or choose Meshtastic, which stops MeshCore first:
sudo bash tools/setup-mesh-bridge.sh switch meshtastic --hardware --directory "$HOME/.local/share/quartermaster-mesh-bridge"
```

On first setup, Meshtastic initializes a simulator, writes the selected region
and TX=false through the official Python API, stops the simulator, and verifies
the saved protobuf before opening the physical radio. Initial region selection
and the final TX=false write are separate operations because the firmware enables
transmission when leaving UNSET. Both run without a physical radio.

Later physical starts validate and reuse the complete saved configuration. The
region must match the bridge configuration, and the saved identity must remain
consistent. The saved Transmit choice, whether enabled or disabled, and modem
settings are preserved. Partial, damaged or mismatched state stops startup;
it is not silently replaced with defaults. Bootstrap and physical operation use
the same persisted MAC identity. Simulation uses separate state and remains
receive-only.

After confirming the region and attached antenna, Desktop's Radio tab can enable
Meshtastic transmission. That choice now survives a bridge restart. To return
to receive-only operation, disable Transmit explicitly in Desktop and apply the
change. Meshtastic's local API can subsequently change its own settings;
TX=false is a configuration safeguard, not a privilege boundary. The bridge
still has no automatic start after a Windows reboot.

OpenHop uses a single CH341 radio and starts with outbound packet injection
disabled. It does not start a forwarding dispatcher or an advertisement loop.
The shared host radio is configured in `bridge.json`, not through the companion's
radio-control commands. Identity and configured channels persist privately;
contacts and the bounded offline receive queue reset on service restart.
Desktop retains its own received message journal.

## MeshCore channels and optional transmission

Configure the exact channel name and secret used by the peer. No public channel
or key is guessed. Initial `meshcore.channels` entries use `index` (0–7), `name`
(up to 32 UTF-8 bytes), and `key_hex` (32 or 64 hexadecimal characters, as supported
by the pinned upstream API). Keep secrets in the private configuration, outside
the repository. Once a compatible companion client changes a channel, the saved
`channels.json` takes precedence over initial configuration on later starts.
Channel updates are persisted before success is reported.

For transmission, confirm the antenna, region, modem settings and locally
appropriate output power. Set `tx_enabled=true` and `meshcore.tx_power` explicitly
in dBm, then request a physical MeshCore start through the controller. The board
bound is 0–22 dBm; that bound alone does not determine permitted use at a location.
The controller rejects this opt-in for Meshtastic bootstrap and for simulation.
Choose **MeshCore TCP companion** in Desktop for an enabled host; the explicit
**MeshCore (receive only)** connection continues to block send actions.

Outbound text uses the pinned upstream companion implementation and one bounded
radio queue. Radio completion is distinct from a peer acknowledgement. Failed
or uncertain sends are not automatically retried. Receive-only mode rejects
transmission, and the host does not expose raw packet sending, remote CLI,
private-key export or arbitrary radio retuning. Only one protocol owns the stick.
MeshCore physical reception and delivery require a matching MeshCore peer and
remain separate from the simulated companion tests.

## Validation and limits

For a practical receive/send check, match the peer's region, modem preset and
channel. Receive a known text from a second radio and confirm it in Messages.
After enabling transmission deliberately, send one reply and confirm it on that
peer. This distinguishes an app connection, a transmitted packet and a received
reply. Meshtastic acceptance does not establish MeshCore acceptance: switch the
host protocol and use a matching peer to test that path separately.

Run the local checks without any USB device or radio service:

```bash
python3 -m unittest discover -s tools/mesh_bridge -p 'test_*.py'
```

The core controller tests use fake Docker results. Tests requiring upstream
packages skip when those packages are absent; install the pinned OpenHop and
Meshtastic Python packages in a disposable virtual environment to run real
loopback companion/protobuf checks. A passing synthetic test does not establish
Linux USB ownership, Docker networking, meshtasticd binary startup, Windows
localhost forwarding, SX1262 reception, or physical protocol switching. Record
those as separate acceptance results after WSL and USB passthrough are ready.

Stop with `bash tools/setup-mesh-bridge.sh stop` under the same Docker privileges.
This retains identities/state. There is no autostart unit to disable and no
automatic restart after a failure or Windows reboot.
