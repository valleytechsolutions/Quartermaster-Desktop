# Desktop and current Quartermaster functionality

This inventory records the reviewed normal application areas against official
[Quartermaster 1.5.15 main, e10ce39](https://github.com/valleytechsolutions/Quartermaster/tree/e10ce39b8490aa41be4d79c995aa529c1744f6cc).
It distinguishes working Desktop integrations from selective imports and work
that still requires a broader engine migration. The general flat-engine baseline
in `VERSION` remains 1.3.1; this update does not relabel that baseline as a full
1.5.15 engine. GPL-3.0 attribution and the existing license files remain in place.

The official release-development head `9bc1ea5c03e5a8577b4aabfac23984e411709c22`
is one commit behind main. The published Companion development head
`9590eb4b8882eea491ea3f10cb1638777fed099b` is also behind main. The only open
official application PR at review time was
[Wardrive Go BLE sharing #11](https://github.com/valleytechsolutions/Quartermaster/pull/11),
head `f8333310ad342380cd6b35d32d88106b9fb6f79e`. That optional phone relay is
unmerged and is not included in Desktop. A local feature branch is not treated
as a published upstream release.

## Implemented in this update

| Area | Desktop behavior and owning code | Validation |
| --- | --- | --- |
| Live device lists | `quartermaster/tracker.py` retains bounded per-kind indexes and eight small query results. Desktop's visible budget is 400 rows per kind, instead of the handheld's 64. Equal timestamps preserve discovery order, rare Bluetooth remains available during continuous Wi-Fi activity, and cold sorting releases the observation lock. | Synthetic 30,000-device queries, concurrent updates, late timestamps, cache bounds and eviction tests. |
| Long-drive device lifetime | Eviction releases full device records after the summary caller releases them. Open-part extrema retain only the data needed for final rows. Canonical address reuse and empty pending-table release reduce retained allocations. | Weak-reference checks for evicted devices, replacement addresses and coordinates; same-address reappearance and repeated rotation. |
| CSV writing and compaction | A writer reuses a bounded serializer workspace and clears it after every row; unusually large fields release their expanded workspace. Compaction releases consumed extrema and shares only a fixed amount of common metadata. | Exact Unicode/quoted bytes and offsets, malformed-row recovery, allocation bounds and final selected rows. |
| Damaged journal preservation | Invalid headers or an observation journal with no valid rows raise an error, so startup recovery retains the original. Mixed damaged/valid journals still salvage valid observations. Header-only journals remain empty. | Direct compaction and startup-recovery tests. |
| Recording names and summary repair | Earlier aircraft/mesh-only recordings reserve their basenames. Summary tail repair reads bounded blocks. Failed summary replacement retains spilled device records; startup no longer deletes those fragments. | Companion-name collision checks, torn large-tail reads and simulated storage refusal. |
| Idle worker memory | Bluetooth batches are released before ordinary or retry waits, including exception traceback references. The part-finishing worker releases completed address-count tables while idle. | Weak-reference checks during fake polling waits and an idle queue worker. |
| Recording without a fix | Settings > Logging > Record without GPS offers Off, Summary only, and Summary + local rows. It defaults to Off. Optional local observations contribute a summary and, in rows mode, separate `.nofix.csv` files. | New workflow tests cover no initial fix, fix acquisition, later outages, delayed reports, filters, rotation, discard and failures. |
| Local recording visibility | Local-only drives appear as Local Wi-Fi + BT in Logs. They open in the existing device tables. Unknown coordinates stay absent; positioned observations keep their actual coordinates. Live status describes local recording. | Library, report, numeric-corruption and active-file deletion tests. |
| Local upload boundary | Local summaries and `.nofix.csv` files have no upload destination. Explicit upload calls also reject them. A later real fix starts normal WiGLE recording under the drive's existing basename. | Every service is tested with a request function that fails if invoked for a local file. |
| Delayed observation placement | A bounded history of usable GPS intervals prevents late reports from receiving a coordinate from a GPS outage. Local timestamps use the computer's clock when the receiver clock is stale. | Synthetic outage followed by a delayed report, with only real positioned rows in the WiGLE file. |
| Managed scan recovery and diagnostics | Failures retain trigger, completion or result phase. A late queued completion is inspected within a bounded tail; a completed scan's read-only results can be retried once without replaying its radio trigger. Result identity and ownership are rechecked. | In-memory event streams, fake session identity, timeout budgets, cancellation, replug fencing and existing recovery-budget tests. |
| Coverage explanation | Recent independent internal scans are distinguished from unserved controlled channels. Disabled, blocked, failed or stale sources lose that explanation. Raw controlled ownership and assignments are unchanged. | Freshness, disabled/replaced interfaces, changed frequencies, multiple internal radios and reconnect tests. |
| Legacy scan parser | Compatible PR #71 parsing/freshness changes and edge-frequency mappings are included. The modular parser also recognizes 4.9 GHz channel numbers. | Stale-block filtering preserves security metadata; between-sweep freshness, observation lag and interface-down behavior are tested. |

Local summary CSVs add an `UnlocatedSightings` column. It distinguishes actual
local observations from ordinary positioned summaries when reports are opened.
Local row CSVs have their own eight-column format with no coordinate columns.
They are never disguised as WiGLE files. The Logs report remains a view of the
selected drive; the separate Sightings map and its accumulated alert filters
continue to use the existing history integration.

## Existing integrations retained

| Area | Present Desktop implementation | Scope |
| --- | --- | --- |
| Wi-Fi discovery | Windows backend plus Linux ordinary and managed backends. | Operating-system channel permissions remain authoritative. |
| Shared USB scans | Selective 1.5.14 scheduler, per-radio identity, channel shares, bounded recovery, ordinary fallback and work balancing. | Standard Linux path with Deep scan and Direct scans off; Windows controls its own channels. |
| Adaptive wardriving | History-derived popular revisits inside managed USB shares. | Optional; a full assigned sweep remains part of the schedule. |
| Independent built-in Wi-Fi | NetworkManager scanning and internet remain independent. | Independent scans and short handoffs can overlap managed USB channels. |
| Bluetooth | Existing Windows and Linux implementations and Desktop multiple-controller wrapper. | New 1.5.15 quiet-session recovery is listed below as migration work. |
| GPS | Serial/gpsd and Desktop Meshtastic integration. LG290P, RTK status, NTRIP and mixed-sentence handling are maintained by the Desktop GPS modules. | Source ownership, settings and hardware acceptance are documented separately in the GPS guide. |
| Logs and analysis | One-drive wardrive reports, virtualized tables, cached log metadata, background analysis and imported formats. | Large-file policy and application memory pressure handling remain Desktop-specific. |
| Alerts and reference map | Desktop detection extensions, Drive Alerts, Recon logs and accumulated Sightings map with filters. | Signature coverage is not claimed to match every newer upstream detection revision. |
| Aircraft | RTL/system ADS-B, aircraft map and existing optional Linux HackRF path. | Hardware reception and selected-decoder compatibility require host acceptance. |
| LoRa | Desktop USB Meshtastic/MeshCore messaging and recording integration. | This differs from handheld cap/GPIO implementations. |
| SDR and sensors | Desktop spectrum, receiver checks, listening and sensor pages. | Radio/driver availability remains platform-dependent. |
| Uploads | Desktop-owned recording admission, configured WiGLE/WDGWars/Wardrift accounts, manual and automatic upload controls. | Current upstream receipt/job improvements require a separate review below; key presence does not establish service acceptance. |
| Lifecycle and memory | Existing page reclamation, bounded caches, memory-pressure handling, Qt-thread collection and local crash diagnostics. | Automated and simulated-radio results do not establish an overnight physical GUI run. |
| Planning | Desktop map planning and saved routes. | A separate Desktop feature set; it is not a handheld-engine import. |

## Remaining migration work and platform boundaries

These are explicit remaining gaps, not features claimed by this selective
update. The source inventory was checked against the upstream README, changelog
and owning modules; physical acceptance is a separate task.

| Area | Current finding | Required next work |
| --- | --- | --- |
| Exact final row accounting across evicted visits | `logbook/summary_rows.py` and the coordinated recovery layer are absent from the flat engine. The tracker lifetime improvement alone does not supply the newer per-visit accounting database. | Migrate accounting and recovery together; test returning addresses, asynchronous rotations, corruption and low-storage failures before claiming exact visit-level totals. |
| Recovery of retained summary fragments | This update preserves failed/interrupted fragments rather than deleting them. It does not automatically reconstruct the newer visit-accounting database from those fragments. | Integrate the upstream recovery model and expose recoverable recordings in Logs. |
| Linux Bluetooth quiet recovery | Upstream `radio/ble.py` tracks fresh metadata, selected controller identity and a bounded discovery renewal budget. Desktop still uses its older flat scanner behind `AllBle`. | Adapt scanner and controller lifecycle together and test stopped/replaced controllers, cached results, exceptions and physical Linux discovery. |
| Alert handoff/cache lifetime | Desktop has its own alert wrapper and existing cache limits. New upstream shared classification LRU, handoff lifetime and sync-lock separation are not fully imported. | Review `alerts/drive_watch.py` with Desktop categories and repeat high-count/alert-storage tests. |
| Custom audio preparation | New upstream bounded custom-file decoding, cancellation, fallback and retry delay are not part of Desktop's current player. | Adapt the player while preserving Desktop tones and Windows playback; validate shutdown and damaged/custom files. |
| Upload receipts and queued jobs | Upstream has later job polling, damaged-ledger isolation, aircraft receipt validation and multipart progress behavior. Desktop's older upload engine plus `sendlogs.py` has not been replaced wholesale. | Port protocol-specific fixes with recorded synthetic responses and unchanged credential storage. Live service tests require an explicit test recording. |
| Remembered SSID hints | Tracker accepts a display hint, but `logbook/wifi_names.py` persistence and UI distinction are absent. | Add bounded exact-BSSID history and separate observed names from remembered display hints. |
| Per-adapter selection UI | Managed components understand selected capabilities, but Desktop Hardware does not expose every new handheld per-adapter band/controller choice. | Add Desktop selectors with migration, stable identity and active-recording locks. |
| Generic ESP node firmware and shared participation | Desktop bundles the 1.2.0 generic node set and keeps generic nodes independent. New native wireless coordination requires compatible hub/leaf firmware and capability negotiation. | Review firmware/protocol ownership together; do not promise disjoint shares for independent nodes or flash devices during an app update. |
| Biscuit/JCMK lifecycle updates | Current engine contains the older generic node modes; later early-reply, cancellation, receipt and reconnect fixes require a coordinated port. | Migrate those normal transport lifecycle fixes with simulated protocol tests, then physical pairing acceptance. |
| Performance diagnostics | Desktop has crash/memory tooling; it does not expose all new handheld drive counters and support-export views. | Reuse normal process/scan metrics in a Desktop diagnostics page without collecting credentials. |
| Interface languages | Desktop is English; newer handheld language catalogs/font shaping are tied to a different UI stack. | Translate Qt surfaces through a Desktop catalog and review layout with fluent speakers. |
| Wardrive Go BLE relay | Official PR #11 is open and unmerged. | Review after upstream acceptance; include explicit enablement and phone/BlueZ lifecycle testing. |
| Scout Companion and cap GPIO | CardputerZero-specific firmware, pin routing, setup and flasher paths. | Keep in the supported CardputerZero product; generic Desktop node support does not imply this hardware profile. |
| DIY AIO, PALPack, CardConverter and display profiles | Board wiring, boot overlays, native cap buses and framebuffer drivers are platform integrations. | Keep in their owning hardware products; do not import host boot changes into Desktop. |
| uConsole, Hackberry and Typix | Specialized handheld support belongs to Quartermaster Lite. | Coordinate shared-core changes through Lite's own pinned core and wrapper tests. |

## Validation record

The complete focused Windows Python 3.14 run covering tracker/CSV/local
recording, legacy parsing, managed scan recovery and coverage passed **582
tests**, with **13 expected platform skips**. The Python 3.12 run passed **579
tests**, with the same **13 skips**, before the final three regression additions;
its final local-recording/helper/parser selection then passed **71 tests**,
including all **16 local-recording tests**. The existing Logs, upload and
Wardrive UI selection also passed **62 tests**, with **4 platform skips**.
These groups overlap and should not be added together.

Helper completion/result tests use fake sockets, fake identities and fake
command results. They run on Windows without opening a Linux privileged socket
or transmitting radio traffic. Full dual-Qt suites, packaged build validation,
Linux helper integration and physical multi-adapter/GPS acceptance must be
recorded by the release checks. No performance claim here is based on reception
yield or hardware tests that this review did not run.
