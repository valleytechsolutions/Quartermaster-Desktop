# Stability updates reviewed against Quartermaster 1.5.16

This local Desktop candidate selectively integrates non-SDR changes from official
[Quartermaster 1.5.16, bafacc1bc3c89de818dbea4690d41476aff6fd69](https://github.com/valleytechsolutions/Quartermaster/commit/bafacc1bc3c89de818dbea4690d41476aff6fd69),
compared with the previously reviewed
[1.5.15 snapshot, e10ce39b8490aa41be4d79c995aa529c1744f6cc](https://github.com/valleytechsolutions/Quartermaster/commit/e10ce39b8490aa41be4d79c995aa529c1744f6cc).
The flat engine `VERSION` remains its API baseline. This is a selective port,
not a claim that Desktop has every handheld feature. Existing GPL-3.0 licensing
and contributor attribution remain in place.

## Integrated non-SDR changes

| Area | Desktop behavior | Primary local evidence |
| --- | --- | --- |
| Dense recordings | Memory checks run every 256 observations, after each Wi-Fi/Bluetooth batch and during upkeep. When over budget, oldest eligible visits can retire without waiting for the idle timeout. | `test_dense_recording_memory.py` |
| Durable retirement | Pending endpoints are marked saved only after acceptance. At most 256 visits are handed to the existing durable summary spill at once; records leave memory only after successful persistence. Existing committed-offset rollback, directory sync and exact per-visit row ownership remain. | `test_summary_visit_accounting.py`, `test_dense_recording_memory.py` |
| Storage pressure | Failure retains accepted records and pauses further eligible observation recording. Retry attempts are separated by four seconds. A successful retry must reach the retirement target before resuming. Permanent ownership errors require a restart. Detection can continue; omitted observation counters stay visible for the drive. | `test_dense_recording_memory.py`, `test_recording_notices.py` |
| Responsive display | The existing nonblocking Controller reads, detached row snapshots and map retention remain. The transactional tracker lock is still not reentrant. | `test_tracker_display_responsiveness.py` blocks a real spill sync and then reconciles exact final counts. |
| Idle CPU | Extrema upkeep uses the existing fresh-record index instead of sorting or walking every unchanged live device. | `test_dense_recording_memory.py` rejects full-history traversal while idle. |
| Grouped alert checks | Queued, currently copied and actively classified Wi-Fi sweeps share an 8,192-observation limit. Whole sweeps are accepted or refused; reservations include copies and the active detector call. Individual priority detections keep their own bounded admission. | `test_alert_sweep_budget.py` |
| Alert persistence | A separate single writer holds at most 1,024 records or 1 MiB of serialized JSONL, including the active write. Slow disk sync does not delay classification of later alerts. Overflow, write errors and final sync errors are explicit. | `test_alert_writer.py`, `test_alert_lifetimes.py` |
| Alert shutdown | Accepted records retain one file owner until completion. Discard fences queued/in-flight appends and preserves earlier file content. Live status retains numeric backlog/error facts from disabled alert sessions. | `test_alert_writer.py`, `test_recording_notices.py` |
| Remembered names | Saves encode at most 256 name rows at a time, keep atomic replacement and release the saved snapshot before waiting again. A remembered name remains a display hint, never an observed SSID or detection/upload evidence. | `test_wifi_name_history.py` |
| Managed USB recovery | A delayed recovery response must still match the exact member, plan, proxy, attachment and attempt before it can advance recovery state. Stop, replug and ownership changes invalidate it without replenishing the attempt budget. | `tests/scan/test_shared_stall_recovery.py` |
| Linux helper reset guard | A reset rechecks the current attachment, absence of a working network/PHY interface, opened character device and USB descriptor. A changed, rejoined or ambiguous target is refused. | `tests/scan/test_usb_recovery_guards.py` uses synthetic sysfs and device operations. |

Desktop retains its existing **100,000 track / 60,000 extrema** live-record
thresholds. Successful pressure retirement targets 80% of the relevant limit.
These limits apply to detailed live records, not total process memory. Compact
per-part ownership, pending input batches, maps and other pages also consume
memory. The handheld's smaller 35,000/25,000 thresholds were not substituted.
A busy checkpoint or concurrent source can temporarily exceed the threshold.

Storage and grouped-check omission counters describe different things. A refused
grouped alert check does not remove ordinary network records. A storage pause
omits new eligible Wi-Fi/Bluetooth observations while preserving accepted visits;
those omissions cannot later be reconstructed. These counters remain in the
current drive's status, including after it stops. Desktop does not yet export
all of the handheld's performance sidecars or retain these counters across an
application restart.

The USB guard performs final userspace checks; it cannot make hotplug and a
kernel operation atomic. Synthetic tests establish decision logic and resource
cleanup, not physical reset behavior on every chipset or kernel. The helper's
protocol remains version 1; app and packaged helper should be updated together.

## Latest feature inventory and platform boundaries

| Official 1.5.16 area | Desktop disposition |
| --- | --- |
| Visit accounting, recovery journals, upload receipts, Bluetooth renewal and custom-tone lifecycle | Already integrated in Desktop 0.2.66; preserved here. See [existing engine integration](PARITY.md). |
| Dense-scan budgets, grouped-alert budget, alert writer and remembered-name save memory | Integrated as described above. |
| Upload destination picker and destination-specific retry | Tracked in the separate Desktop upload UI/worker change. Existing manual admission and receipt protections must remain; this stability port does not test live destination acceptance. |
| Listen mute that leaves recording active | Tracked in the separate Desktop Listen control change. Mute must leave recording active; this stability port does not replace that audio-control acceptance. |
| ADSBee USB and HackRF/receiver improvements | Tracked separately in [receiver provenance and acceptance limits](RECEIVER_UPSTREAM.md). USB support does not imply ADSBee wireless/ESP-NOW support or Windows HackRF reception. |
| USB startup diagnostic evidence | Desktop retains its current diagnostics. The latest handheld's detailed attachment-scoped initialization/reset evidence and corresponding screens are not fully ported by this stability change. |
| Scout/header connector routing and power ownership | CardputerZero hardware-specific. Desktop must not copy cap GPIO, serial-console or boot-overlay controls onto ordinary PCs. |
| Wireless ADSBee / coordinated node participation | Requires its own compatible firmware, capability negotiation and transport acceptance. A USB receiver port does not establish that compatibility. |
| Handheld layout, controller selectors and language/font work | Separate UI stack. Desktop retains Qt, its Windows backends and its own responsive table/map behavior. |
| uConsole, Hackberry and similar handheld-specific development | Belongs in Quartermaster Lite. This Desktop port does not add board-specific support. |

The existing independent NetworkManager scan and internet behavior, managed USB
sharing, adaptive popular-channel revisits, no-GPS local recording exclusion,
one-report Analyze workflow and historical Alerts/Sightings map filters remain.
See [scanning provenance](SCANNING_UPSTREAM.md) for the earlier shared-scan ports
and [receiver provenance](RECEIVER_UPSTREAM.md) for receiver-specific work.

## Validation scope

Focused tests use synthetic observations, filesystem failures, fake clocks and
inert serial/USB operations. They do not send observation uploads, use account
secrets, play real audio, open a physical adapter or reset hardware. The new
Windows USB tests map Linux-only sysfs filename syntax through a fake OS facade;
real attachment identity changes and file ownership are still tested.

The groups are run sequentially to keep host load controlled. Both supported
Windows Python/Qt environments must pass before calling this candidate validated.
These targeted checks do not replace Linux runtime tests, physical multi-adapter
acceptance, overnight GUI testing or an eventual packaged release check. This
inventory describes local work and does not imply publication or installation.
