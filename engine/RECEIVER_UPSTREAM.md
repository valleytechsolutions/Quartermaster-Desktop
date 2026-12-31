# Receiver updates from Quartermaster 1.5.16

These are selective ports from official Quartermaster at
[`bafacc1bc3c89de818dbea4690d41476aff6fd69`](https://github.com/valleytechsolutions/Quartermaster/commit/bafacc1bc3c89de818dbea4690d41476aff6fd69).
The general vendored baseline in `VERSION` is unchanged. Existing GPL-3.0
licensing and attribution remain in place.

## ADSBee USB

`quartermaster/adsbee.py` adapts the upstream CSBee v2/v3 parser and exclusive
USB session. `qmdesk/adsbee_aircraft.py` adapts the recorder and viewer integration
to Desktop's existing aircraft store, journal, summary and export interfaces.
`skyview.Viewer._consume_feed` is shared by ordinary file feeds and decoded USB
snapshots; no raw aircraft frames are synthesized.

The Stick page offers **ADSBee USB (experimental)** and a separate saved receiver
serial. The default remains **Auto (RTL-SDR or system feed)**. Source changes are
locked during a wardrive or aircraft viewing session. ADSBee does not reserve an
RTL-SDR stick or change the host GPS source. The aircraft viewer shares the drive's
decoded snapshot rather than opening another USB connection.

Discovery is passive and requires the application USB descriptors
**Pants for Birds / ADSBee 1090**. A shared RP2040 USB ID alone is insufficient.
Identified ADSBee ports are excluded from automatic GPS probes, node discovery
and ESP32 flashing choices. A missing or duplicate USB serial is rejected.
Windows discovery uses pyserial metadata; COM names retain their Windows identity
instead of being expanded into filesystem paths. Windows serial access remains
exclusive. Actual descriptor availability still requires physical validation on
the receiver and its installed firmware/driver.

During a selected session the backend queries the console protocol and log level,
temporarily requests CSBEE/SILENT, verifies those settings, and restores only its
own changes when the same receiver remains connected. It does not save device
configuration, flash firmware, reset hardware or alter radio/GPS settings.
An unplug or process exit may prevent restoration. An unfinished serial close
retains its reservation and cannot start a second owner.

The parser caps its recent cache at 512 aircraft, bounds input lines/queues, and
expires observations after 60 seconds. Unchanged coordinates do not gain a new
position time. Gate reopening cannot borrow an older aircraft position and label
it with a later host location. Invalid non-ICAO identities are not truncated into
six-digit ICAO addresses; unqualified speed and dBm-as-dBFS values are omitted.

The separate ADSBee wireless/ESP-NOW firmware and hub-node transport are not
enabled by this USB source. Its checks do not establish wireless interoperability.

## HackRF One and Pro

The existing receive-only Linux transport remains the 2.4 MS/s signed-8-bit to UC8
compatibility path for a compatible `hackrf_transfer` and FlightAware `dump1090-fa`.
This update carries upstream's cancellation-aware capability probing and safe
cleanup when a transport thread never started. It does not enable Pro's optional
4-bit/16-bit precision modes, change sample rate, or claim an RF sensitivity gain.

Passive Windows inventory recognizes compatible `1d50:6089` devices, preserves
their reported product label and unique full USB serial, and retains driver
diagnostics. Native HackRF reception remains unavailable on Windows; discovery
does not establish reception support.

Great Scott Gadgets documents Pro as backward compatible with One. The current
host USB enum continues to expose `0x6089` under the legacy One name, so this port
does not invent a new Pro PID or infer model identity from that shared identifier.
See the [official Pro description](https://hackrf.readthedocs.io/en/latest/hackrf_pro.html)
and [official host API](https://github.com/greatscottgadgets/hackrf/blob/main/host/libhackrf/src/hackrf.h).
Model-specific physical acceptance remains required.

## Local validation limits

Synthetic tests cover CSBee checksums, validity flags, freshness, bounded caches,
exclusive ownership, restoration, reconnect pinning, journal/export output,
shared viewing, capture cleanup, Windows COM identity, discovery exclusions and
source-control locking. They use fake USB/serial transports and do not submit
aircraft data to external services.

The dedicated Windows receiver/GPS group passed in both Python 3.12/Qt 6.8 and
Python 3.14/Qt 6.12: **126 passed, 41 skipped** in each. The skips include Linux
HackRF pipe/process/flock checks and an existing GPS platform check. Those tests
must run on Linux before claiming Linux runtime validation of this candidate.
Physical ADSBee reception, disconnect/reconnect, long-drive reliability, Pro RF
behavior and live service acceptance remain separate acceptance checks.

Radio reception changes taken from the later 1.5.17 candidate are recorded in
[candidate provenance](CANDIDATE_1517_UPSTREAM.md).
