# Desktop engine integration

Desktop 0.2.66 integrates the recording, Linux Bluetooth, upload and worker-lifetime
updates reviewed against official [Quartermaster 1.5.15, e10ce39](https://github.com/valleytechsolutions/Quartermaster/tree/e10ce39b8490aa41be4d79c995aa529c1744f6cc).
The flat engine `VERSION` remains the 1.3.1 API baseline. These selective ports
preserve Desktop's Qt interface, Windows backends, detection extensions and GPL-3.0
attribution; they do not claim identical hardware capabilities across editions.

The subsequent local 1.5.16 stability review is documented in
[stability provenance and parity inventory](STABILITY_UPSTREAM.md). Desktop 0.2.69 adds
selected changes from the [1.5.17 candidate](CANDIDATE_1517_UPSTREAM.md).

## Recording and recovery

| Area | Integrated behavior | Validation coverage |
| --- | --- | --- |
| Per-visit row accounting | Private binary ownership sidecars and a disk-backed count index associate each retained public row with its original device visit. Counts commit only after successful compaction and replacement. | Eviction, returning addresses, rotation, equal signals, corrupt ownership, failed SQLite writes/commits and failed compaction. |
| Durable memory reclamation | Dense-pressure summary batches of at most 256 devices are saved and synced before those devices leave memory. Partial writes roll back to a committed offset before retry. | Refused writes, partial append/retry, repeated storage refusal and bounded tracker growth. |
| Storage pause | Failed spills pause eligible Wi-Fi/Bluetooth observation recording. Detection continues; bounded retries resume recording only after the retirement target is reached. Wardrive retains omission counters and explains permanent recovery errors. | Engine failure injection and visible pause/final-save notices. |
| Responsive display during saves | Live rows and counters use bounded detached snapshots when a recording transaction owns the tracker. Map and locator refreshes can wait for a later tick. Exact engine queries retain their normal blocking behavior. | A real spill blocked inside sync while Controller status/live/tick/hunt return promptly, followed by exact final visit reconciliation. |
| Device identity | Valid MAC addresses use a common canonical identity, so changing letter case cannot create a second visit. | Mixed-case observations and lookups; arbitrary non-MAC IDs remain unchanged. |
| Coordinated recovery | Complete temporary aircraft/mesh journals can finish interrupted saves. Damaged or ambiguous evidence and journals with existing outputs are preserved privately in `.recovery`. Logs offers a recovery-folder action. | Missing, damaged, partial and temporary journals; existing outputs; storage refusal; recovery files excluded from uploads. |
| Honest summary completion | Unresolved compaction or ownership failures retain evidence instead of publishing apparently exact final counts. Live/checkpoint counts remain provisional. | Interrupted finalization and failure preservation. |

Recovery can salvage public recording rows and retained fragments. It cannot
reconstruct observations that never reached disk or invent a complete historical
summary from visit ordinals alone. Keep retained evidence until it has been
reviewed. Public WiGLE columns remain unchanged.

Desktop 0.2.65's indexed 400-row live views, bounded CSV workspace, delayed-GPS
placement, companion basename reservations and optional local no-GPS recordings
remain in place. `.nofix.csv` and local summary companions have no upload
destinations. Analyze remains one wardrive at a time; the separate Alerts and
Sightings maps retain accumulated history and their existing filters.

## Bluetooth and helper lifecycle

| Area | Integrated behavior | Validation coverage |
| --- | --- | --- |
| Linux Bluetooth discovery | A private connection and discovery lease per controller, explicit operation timeouts, physical identity checks and cancellation fencing. | Stopped/replaced controllers, cached data, late replies, failures, shutdown and reconnect. |
| Quiet recovery | A 60-second quiet threshold, 300-second cooldown and at most three renewals per controller session; budgets survive reconnects. | Fake clocks, controller replacement and recovery budget exhaustion. |
| Multiple Bluetooth controllers | Independent reception health and strongest-result deduplication; one failed receiver does not suppress healthy receivers. | Shared inventory snapshots, hci1/hci10 separation and stale RSSI with changed metadata. |
| Idle memory | Wardrive/Recon release batches, final records and exception tracebacks before idle waits. | Weak-reference and retry-wait checks. |
| Biscuit backend startup and shutdown | The bundled source has run/client identity guards, early status preservation, cancellation between requests, late callback detachment and bounded adapter-enumeration waits. The Nodes page runs it (`qmdesk/nodemode.py`), and the JCMK node beside it. | Fake helper replies, startup/stop races and reconnects. |
| Helper requests | Cancellation checks every 0.1 seconds within the original deadline, with each command sent once. | Closed connections, encoding/send races, invalid timeouts and cancelled waits. |

Desktop's bundled `SixGhzNode`, `BiscuitNode`, `JcmkNode`, `read_enow` and
`read_espnow` already match the reviewed official snapshot by AST comparison.
No firmware or daemon protocol change was needed. Windows Bluetooth keeps its
existing operating-system backend. Physical BlueZ recovery and radio acceptance
remain separate from simulated protocol tests.

## Uploads, alerts and display hints

| Area | Integrated behavior | Validation coverage |
| --- | --- | --- |
| Queued upload jobs | WDGWars job IDs remain pending until a receipt confirms completion; saved jobs are polled after restart. | Accepted/queued/failed jobs, bounded polling and retry budgets. |
| Multipart uploads | Confirmed progress is durably checkpointed before the next aircraft or mesh request. | Cancellation, restart, interrupted checkpoints and individual part receipts. |
| Receipt validation | Aircraft receipts distinguish parsed records from credited records. Missing or malformed confirmation is not success. | Synthetic service fixtures, optional metadata errors and partial receipts. |
| Source and ledger identity | A receipt cannot mark replacement content delivered. Damaged ledger history is preserved and uncertain files are held. | Atomic source/key replacements, damaged ledgers and failed writes. |
| Manual upload admission | Files and destinations are captured when requested; later logs or newly configured destinations are excluded. Admission persistence runs on the worker. | Concurrent selection, cancellation and responsive UI snapshots during fsync. |
| Alert lifetime | Weak device handoffs, a bounded 8,000-entry classification LRU, full-frame cache identity and separate display/log locks. | Eviction, rotating addresses, later-frame evidence, concurrent classification and blocked storage. |
| Alert disposal | Accepted work retains its file owner until complete; discard fences delayed writes and preserves earlier appended records. | Slow writes, stop/restart, discard and shared audio ownership. |
| Custom audio | Bounded local WAV/optional MP3 preparation, cancellation, fallback, retry delay and generated-cache retention. Desktop's built-in sounds and Windows playback remain. | Synthetic decoder/player failures, shutdown races, retired workers and saved settings. |
| Remembered names | A bounded exact-BSSID history supplies clearly labeled display hints to Wardrive and Recon. | Actual names take precedence; remembered names never become detection evidence, observed SSIDs or upload fields. |

No real wardrive uploads are required by these tests. Credentials keep their
existing storage location. Service authentication and live receipt acceptance
must be distinguished from synthetic response validation.

## Remaining platform work

| Area | Boundary |
| --- | --- |
| Per-adapter UI | Desktop does not expose every newer handheld band/controller selector. Stable identity, settings migration and active-recording locks need a separate UI change. |
| Generic ESP nodes | New coordinated participation and observation timing require compatible hub/leaf firmware and capability negotiation. Independent nodes can overlap managed USB shares. |
| Biscuit/JCMK mode interfaces | Compatible engine/daemon backends are present in the source; the handheld node-mode wrappers are not exposed by Desktop. The unused Biscuit module is not included in the Windows executable. |
| Diagnostics and languages | Handheld support-export screens and language/font catalogs use a different UI stack. Desktop retains its own crash/memory tooling and English interface. |
| Wardrive Go BLE relay | Official PR #11 was unmerged at review; its optional phone relay is not included. |
| Scout and board profiles | CardputerZero cap GPIO, boot overlays, DIY AIO, PALPack, CardConverter and framebuffer profiles belong to their hardware products. |
| Handheld-specific work | New uConsole, Hackberry and Typix integration belongs in Quartermaster Lite. Existing Desktop compatibility remains. |

Managed Linux USB sharing, adaptive popular-channel revisits and independent
NetworkManager scans retain their existing scheduling behavior. Independent
scans and assignment handoffs may overlap; Windows controls its own channels.
See [scanning provenance](SCANNING_UPSTREAM.md) and the
[shared scanning guide](../docs/Shared-USB-scanning.md).

## Release validation

The regression suite includes synthetic filesystem, network, D-Bus and helper
failures and runs in both supported Windows Qt environments and Linux CI.
Release gates also include lint, packaged startup, GUI disposal and simulated
scan soaks. Exact completed results belong in the release record; focused test
groups overlap and must not be added together.

Software checks do not establish physical RF yield, live correction-source
accuracy, hardware power-loss durability or overnight GUI stability. Linux
multi-adapter hardware, extended driving, Meshtastic and low-memory acceptance
remain explicit follow-up checks.
