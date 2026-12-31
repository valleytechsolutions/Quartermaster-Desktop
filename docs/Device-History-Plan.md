# Device History: local wardrive cross-reference

Design and review checklist for the Device History work released in 0.2.67.
This page records the design goals, including broader ideas that are not a
promise of implemented controls. See [Device History](Device-History.md) for the
current supported workflow and interpretation limits.

## Workflow

Device History covers supported recorded Wi-Fi and Bluetooth addresses, including
ordinary observations that never triggered an alert. Start from a log, a date/time
range, a place on the map, or an address/name search. Select an observation to see
its saved details, then expand its history across all available local recordings.
The existing historical Alerts/Sightings maps and their filters remain available.
Analyze continues to open one wardrive report at a time.

The original interface goals were:

- A log browser with capture dates, protocol counts and indexing status.
- A paged device table filtered by time, protocol, address/name and map area.
- A selected-device summary: observed address, protocol, recorded names, first
  and last observation, number of visits, number of source logs and saved places.
- A timeline and map linked to a visit table. Selecting a visit opens its source
  log and highlights the matching record when that source remains available.
- A “History across all logs” action from a selected row in Logs/Analyze.
- Clear empty, indexing, partial-data, canceled and unavailable-source states.

## Data and identity

Match canonical addresses within their protocol namespace. An equal address is
an observed identifier match, not proof of one physical device or its owner.
Wi-Fi BSSIDs and Bluetooth addresses remain separate. SSIDs, advertised names and
manufacturer labels are searchable attributes, not identity keys. Randomized or
locally administered addresses receive an explanation; do not silently combine
them using names, proximity or similar signal strengths.

Preserve the source path, source record reference, capture identity, observed
timestamp and its available precision, protocol, address, name, position, RSSI,
channel/frequency and relevant fields actually present in each supported format.
Never infer a missing timestamp from a filename as if it were recorded evidence.
Never turn an unlocated record into a map point at zero coordinates. Map points
represent where the receiver heard the signal, not a measured transmitter location.
Expose incomplete or conflicting source information without inventing history.

Show both sightings and grouped visits with documented grouping rules. Multiple
exports or companion records from one capture must not silently inflate visit
counts. Preserve provenance when sources contain conflicting observations.
Imported logs, compressed WiGLE logs and compatible local observation sidecars
should participate where their recorded fields support the query.

## Performance and lifecycle

Use a persistent SQLite index with bounded, streaming imports and transactions.
Keep source metadata and observation queries indexed for address, protocol, time,
capture and position. Use paged table models, bounded map results and aggregation
at broad zoom levels instead of constructing one widget per observation.

An incremental background indexer checks new, changed and missing files, supports
cancellation, reports progress and resumes safely after interruption. File metadata
is a change hint; source identity and duplicate handling need stronger validation.
Do not rescan every log during selection, map movement or page refresh. Keep Qt
objects on the UI thread and retire inactive page workers without stale callbacks.
Index rebuilds must leave recordings intact and preserve a usable prior index until
the replacement is committed. Explicit Discard actions must propagate correctly.
Define missing/deleted-source retention clearly rather than treating missing files
as either current evidence or an instruction to destroy retained history.

## Acceptance

Test multiple logs containing the same address, distinct Wi-Fi/Bluetooth addresses,
name changes, randomized-address warnings, repeated visits, duplicate imports,
time-zone boundaries, missing location/time, malformed and compressed files,
changed or missing sources, discard propagation, cancellation and interrupted
index updates. Measure startup, query latency, memory and UI responsiveness with
large synthetic archives and repeated open/close cycles.

The feature operates on local data. It does not upload logs or perform a cloud
lookup to correlate devices. Optional exports should contain only the selected
results and retain their source references and interpretation limits.
