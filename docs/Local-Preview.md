# Desktop 0.2.67 integration inventory

The 0.2.67 update combines
Windows RTL-SDR support, selected official Quartermaster 1.5.16 updates, and
explicit Linux host connections for USB-to-SPI mesh radios.
This page retains the inventory assembled during development. For the published
release description, see [0.2.67 release notes](../packaging/release-notes/v0.2.67.md).

## Changes

- LoRa's Send button submits the same draft as Enter for both Meshtastic and
  MeshCore. USB serial companion discovery covers Windows and macOS as well as
  Linux, while retaining device reservations. macOS setup points to the native
  MeshtasticD installation instead of offering the Linux service installer.
- Changing Meshtastic Transmit preserves custom modulation settings. Delivery
  labels distinguish a failed request from a message whose delivery could not
  be confirmed after a connection loss.
- Windows RTL-SDR discovery includes missing drivers. An isolated descriptor
  helper checks receiver identity without starting reception. Native tools use
  the selected identity, and decoder shutdown follows Windows process rules.
- Aircraft offers explicit ADSBee USB selection alongside RTL-SDR and the
  existing experimental Linux HackRF receiver. GPS and node probes exclude
  descriptor-qualified ADSBee devices. HackRF cancellation and cleanup are
  updated; Windows discovery does not enable the Linux transport.
- Radio has a speaker mute independent of recording and receive settings. On
  Windows the app plays the sound itself. Slow tool-capability checks leave the UI
  event thread free.
- Logs can upload to one selected service. Existing receipt, source-identity,
  uncertain-delivery and automatic-upload behavior is preserved.
- Dense recording retirement, storage-pressure admission, bounded alert writes
  and grouped-check budgets follow the reviewed 1.5.16 behavior while retaining
  Desktop's indexed queries and transactional visit accounting.
- MeshStick discovery and explicit companion-host connections distinguish the
  CH341 USB-to-SPI transport from firmware-based serial radios. The Windows
  bridge requires a Linux host service and exclusive ownership of the stick.
- Device History indexes local Wi-Fi and Bluetooth observations in the background.
  Bluetooth is the initial search focus. Open a log, choose a recorded trail
  point and its time/place window, then select an identifier to browse its
  recorded history across the local archive. Earlier evidence is shown separately
  from the signals around the selected point. Paged tables, bounded
  map/timeline data, cancellation and inactive-page cleanup keep the UI responsive.
  Explicitly discarded recordings are also removed from the history index.
- History discovery ignores LoRa-only journals. New or changed sources with no
  supported observations do not rebuild the archive's signal and visit summaries.
- Logs accepts local files and folders by drag and drop, including Biscuit backup
  archives and ZIPs. Imports use the cancellable background workflow and retain
  missing timestamps or coordinates without inventing them. Large Biscuit
  backups are processed one session at a time; JSONL input is streamed.
- Initial Wi-Fi and Bluetooth recording credit follows the writer's acceptance
  of the row. Failed writes remain eligible for a later retry without counting
  the same visit twice. Buffered acceptance is not a guarantee of a later
  successful filesystem flush.
- Receiver worker startup and shutdown handle partial failures, unplugging and
  unfinished native helpers without losing ownership of running work.
- Windows receiver discovery retries temporary descriptor failures. Companion
  connection loss reports uncertain message delivery accurately, and repeated
  reconnection backoff stays bounded through extended operation.
- The Meshtastic bridge preserves node identity and the saved Transmit choice
  through bridge service/container restarts with the physical radio connected.
  A Windows reboot was not part of this validation. New setup and simulation start receive-only.
  Reusing state requires a complete saved configuration, matching region and
  valid identity; partial, damaged or mismatched state stops startup.
- The optional MeshCore host adds persistent selected channels and an explicit
  transmit opt-in with bounded message queues. Simulated companion checks are
  separate from acceptance with physical MeshCore radios.
- MeshCore command timeouts discard the old connection before another command
  can use it. Late replies cannot confirm a newer message, and uncertain sends
  are retained for review without automatic retransmission.
- The Windows package includes QtWebEngine for the optional MapLibre renderer.
  The built-in renderer remains the default. See [Offline maps](Offline-maps.md)
  for local files, saved regions, OpenFreeMap and renderer settings.

## References and boundaries

- [Windows SDR setup](Windows-SDR.md)
- [Receiver provenance](../engine/RECEIVER_UPSTREAM.md)
- [Stability provenance](../engine/STABILITY_UPSTREAM.md)
- [Logs and uploads](Logs-and-uploads.md)
- [MeshStick integration](meshstick.md)
- [Local WSL2 bridge preparation and acceptance](MeshStick-Bridge.md)
- [Device History](Device-History.md)

This is selective platform integration, not a claim that every CardputerZero
hardware feature runs on Windows. New board-specific handheld work belongs in
Lite. Physical ADSBee/HackRF acceptance, low-memory Linux hardware, live upload
receipts and extended driving remain separate from unit tests and simulations.
The USB ADSBee port does not include its wireless aircraft bridge. One SX1262
does not listen continuously to two different modem profiles at once.

Analyze remains one wardrive report at a time. The accumulated Alerts/Sightings
maps and their existing filters remain available.
