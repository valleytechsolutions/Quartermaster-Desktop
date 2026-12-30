# Quectel LG290P and RTK

The Waveshare LG290P GNSS RTK module can provide ordinary satellite positioning without a correction service.
RTK additionally needs compatible, live RTCM corrections from a nearby reference station or a network service.
Leaving the receiver powered for longer does not supply those corrections. A GPS fix and an RTK fix are different
states; an unlit RTK indicator alone does not mean the receiver has no position.

## Connect the receiver

1. Connect its GNSS antenna as described in the board documentation, with a clear view of the sky.
2. Connect the module's USB data port to the computer. Close serial terminals or other GPS applications that hold
   that port. On Windows, confirm the board's CH343 USB serial driver has created a COM port.
3. Open **Settings > GPS > GPS source** and select **Quectel LG290P (the module's port)**. The profile checks
   460800 baud first, then 115200, 38400 and 9600. A CH343 bridge alone does not identify its attached receiver;
   choose the profile for the LG290P you connected.
4. Open **Hardware**. With a fresh fix, the GPS card shows fix quality, coordinates, satellites, HDOP, altitude
   above mean sea level, baud rate, incoming GNSS report rate and firmware version. Reports can arrive even when
   their fix quality is invalid; a nonzero report rate alone does not establish a position.

The selected GPS feeds the app's existing map, wardrive and location-dependent features. The receiver can send
positions faster than the UI refreshes; this does not change the wardrive's logging interval. Decimal places on
the screen are not a measured accuracy guarantee.

The explicit selection reserves the serial port so node discovery, LoRa discovery and flashing leave it alone.
Corrections use that same GPS connection. Quartermaster sends read-only version, receiver-mode and protocol
queries; it does not change firmware, switch the receiver to base mode, or persist receiver settings.

The app retries a disconnected port. If Windows assigns a different COM number after moving the USB cable,
select the new port. On Linux, a `/dev/serial/by-id/` path can provide a stable selection.

## Receiving data but no position

Separate the serial link, satellite reception and RTK solution:

1. **No incoming reports:** check the USB data connection, selected port, driver, permissions and whether another
   application holds the port. The LG290P profile tries 460800 baud first.
2. **Reports arrive but zero satellites / invalid fix:** check the antenna connection and clear sky view, keeping
   the antenna and receiver connected as the board manufacturer specifies. Correction credentials cannot fix a
   missing satellite signal. Avoid resetting the receiver or changing constellation masks before collecting evidence.
3. **A standalone fix but no RTK light:** normal GNSS is working. RTK additionally requires a compatible live
   correction stream. A long wait alone does not provide it.
4. **Corrections arrive but no RTK fixed solution:** check the provider's coverage, mountpoint and receiver
   compatibility, along with correction age and reception conditions. Transport status is separate from fix quality.

For a recurring interruption, note the time, report rate, satellites, quality, firmware and port status. Do not
share raw position sentences or service credentials publicly. The LG290P protocol supports read-only queries for
enabled constellations, signal masks and elevation/CNR thresholds. Antenna-status commands documented for other
Quectel models must not be assumed to work on the LG290P.

## Optional NTRIP corrections

An NTRIP service streams RTCM over an internet connection. Obtain the caster hostname, port, mountpoint and any
account credentials from a provider that covers your area and supports your receiver. Availability, cost and
coverage vary. A local base station is another option, but requires its own setup and correction link.

1. Open **Settings > GPS > RTK corrections > Configure**.
2. Enter the service's hostname, port, mountpoint, username and password. Use **TLS** when the service supports it;
   its port must match. Certificates are verified. Without TLS, credentials and any transmitted position are
   exposed to the network.
3. Enable **Send position to service** when required by the provider, especially for a virtual reference station.
   This sends only fresh GGA positions from the selected receiver. Leave it off if the service does not need them.
4. Turn on **Enable RTK corrections**, then save. The connection starts only after the LG290P identifies itself
   as a rover with RTCM input enabled. The app explains missing prerequisites on the Hardware page.

Correction settings are local to this computer. Windows protects the saved password with user-scoped DPAPI;
Linux uses a user-only settings file. Do not copy credential files into reports or version control.
Corrections are disabled by default, and the app does not enroll you in a service.

## Read the status correctly

| Hardware status | Meaning |
| --- | --- |
| Standalone GNSS | Normal satellite positioning; usable for wardriving. |
| Differential GNSS | The receiver reports a differential solution. |
| RTK float | The receiver reports an RTK float solution; integer ambiguities remain unresolved. |
| RTK fixed | The receiver reports a fixed RTK solution. Accuracy still depends on conditions and the reference data. |
| No fresh GPS fix | The position is missing, invalid or older than ten seconds. It is not used as a live position. |

“Receiving RTCM corrections” confirms transport only. The **receiver's GGA quality** determines whether the
solution is standalone, float or fixed. The GPS card also shows correction age and reference-station ID when the
receiver reports them. Losing the serial connection invalidates the displayed position and receiver metadata.

The client supports legacy ICY responses and HTTP NTRIP responses, including chunked transfer. Only complete RTCM3
frames with valid transmission checksums are sent to the receiver. The queue is bounded, old frames expire, and
connection failures retry without blocking the UI. Credentials and raw position sentences are not logged.

## Validation limits

Automated checks cover parsing, stale metadata, port ownership, repeated connection cleanup, local simulated
casters, correction framing, bounded queues, settings storage and dialog layout. These checks do not prove
centimetre accuracy. End-to-end RTK acceptance requires a compatible correction source and outdoor testing.
This integration is a rover client; base-station setup, raw-observation recording and post-processing are separate
workflows.

## References

- [Waveshare LG290P module](https://www.waveshare.com/lg290p-gnss-rtk-module.htm)
- [Quectel LG290P03/LGx80P03 protocol specification](https://www.quectel.com/content/uploads/2024/09/Quectel_LG290P03LGx80P03_GNSS_Protocol_Specification_V1.1.pdf)
- [BKG NTRIP documentation](https://igs.bkg.bund.de/ntrip/about)
