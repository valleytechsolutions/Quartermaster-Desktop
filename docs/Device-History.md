# Device History

Device History searches the Wi-Fi and Bluetooth observations already saved on this
computer. It includes ordinary signals as well as signals that triggered an alert.
Available in Quartermaster Desktop 0.2.67 and later. Version 0.2.68 makes search,
discovery results and complete encounter navigation more prominent.

![Bluetooth identifier history with synthetic observations](screenshots/device-history-bluetooth.png)

*Synthetic sample data. [Whole archive view](screenshots/device-history-wide.png)
and [selected-log view](screenshots/device-history-source.png).*

The page has two tabs. **Find a device** starts from a name or an address and shows every time and place it was
recorded. **Time and place** starts from a moment or a spot and lists every device recorded there, with the log each
one came from.

## Pick a time and place

![Every device recorded at one time and place, and the other times you were there](screenshots/time-and-place.png)

*Made-up sample data. [On a narrow screen](screenshots/time-and-place-narrow.png).*

1. Open **Time and place**. Set **When** to a date and time, and how many minutes either side count.
2. Set **Where**: tap the map, type or paste a latitude and longitude, or press **Here** for your GPS position. Choose
   how far around it counts. Leave out the time to ask about a place, or the place to ask about a time.
   **Last drive** jumps to the end of your latest drive and **Clear** starts again.
3. The list shows each device recorded then and there: when it was heard, its best signal, how many of your logs have
   it at all, and **From log**, the log that holds it. Narrow it by name or address, by Wi-Fi or Bluetooth, or by log.
4. Select a device. **Open log** opens that log at the device. **Full history** shows every other time and place it was
   recorded.

**Times you were here** lists each time your logs put you at the chosen place. Click one to set the time.
When nothing was recorded then and there, a **Go to** button jumps to the closest record in time.

It also works the other way round. Find a device, select one of its visits and press **Who else was here?** to list
everything recorded within 5 minutes of it at that place.

Only single records with a time count here, not summary ranges. The place is where you were when you heard the device,
not where the device was. The map shows your offline map first and loads online tiles only if your map settings allow it.

## Start with a log

1. Open **Logs**, use its search field to find a recording by date, filename or
   imported device details, select it, and choose **Device history**. The same
   action is available in the log's context menu.
2. The **Local signals** table lists identifiers from that recording. Choose a
   Wi-Fi, Bluetooth LE or Bluetooth classic row.
3. The detail panel expands that exact recorded address and protocol across
   **all indexed logs**. It shows observation and summary counts, source logs,
   first and last recorded times, a reception map, a visit timeline and a paged
   record table.
4. Select a record, map point or visit. **Details** shows its recorded fields,
   source reference, available channel/frequency, signal level and metadata.
   **Open source log** verifies the source and opens the log analyzer with that
   identifier selected. A supported Recon JSONL source opens its referenced
   original line in a plain-text preview instead.

![Find a saved log, narrow signals and open complete history](screenshots/device-history-tour.gif)

*Silent walkthrough with fictional recordings. No physical radio or online
account is required to explore the local archive.*

Static views: [find the recording](screenshots/logs-history-search.png),
[browse matching signals](screenshots/device-history-discovery.png), and
[open complete encounters](screenshots/device-history-encounters.png).

Inside an open log, select a Wi-Fi or Bluetooth row and choose **Device history**
or right-click **History across all logs**. The same history action is available
from the device table on **Analyze**. Analyze still opens one wardrive report at
a time. The existing accumulated Alerts/Sightings maps and filters remain available.

**Import logs…** uses the existing [log import workflow](Logs-and-uploads.md#import-logs-from-other-devices).
For example, import your Biscuit Pro logs using a Biscuit Manager `.biscuitbackup`
file, its shared ZIP backup, or a WiGLE CSV export. Each imported drive joins the
local library. Selecting a Wi-Fi or Bluetooth identifier can then show its
recorded encounters across both those imported drives and this computer's logs.
Importing and searching this library do not require sending logs to an online
platform. WiGLE, WDGWars and Wardrift uploads remain a separate workflow.
Imported Wi-Fi and Bluetooth observations keep missing timestamps or positions
blank. They remain searchable by address and name. A missing position is not
plotted on the map, and a missing timestamp cannot match a date-range filter.
After the import finishes, Device History updates its index when visible or when
you return to it. Completed Desktop wardrives also trigger a background update
when you return, including multiple drives completed while another page was
open. Canceling an update leaves that refresh pending for the next visit.
**Update index** also checks for logs added outside the app.
WiGLE logs, gzip-compressed WiGLE logs, supported local summary/no-fix companions,
imported recordings and compatible local Recon/drive JSONL observations can
participate. Only Wi-Fi, BLE and Bluetooth classic addresses are included;
aircraft, cellular and LoRa identifiers use their existing pages.

## Read when it was heard

A selected signal opens on **Visits**: one row for each time it was around, with the day, the local time, how long,
where you were, the best signal and the number of records. **From log** names the log. Records at most 10 minutes apart make one visit. Click a
visit, a point on the map or a mark on the timeline to select it. **Every record** shows the full table of single
records with its page controls.

**☆ Bookmark** keeps the signal on the [Bookmarks](Bookmarks.md) page.

## Filter likely Bluetooth device types

![A previous log filtered to likely headphones, with complete selected history](screenshots/device-history-types.png)

*Synthetic names and observations. The discovery list is scoped to one log;
the selected signal's history spans the fictional archive.*

Open a previous recording from **Logs > Device history**, then choose a **Likely
device** filter. You can narrow the list to phones, headphones and earbuds,
AirPods, Beats, tablets, computers, watches, speakers or trackers. **All types**
keeps the complete list; **Unknown** and **Conflicting** keep uncertain evidence
accessible.

The type is a name-based estimate from recorded Bluetooth names in the local
archive, including earlier names for the same recorded address and protocol.
The result and selected-device details explain the hint. A manufacturer name by
itself does not identify a phone or accessory, and a matching name is not proof
of a model, owner or physical device. For example, a Beats Pill is a speaker,
while named Beats earbuds belong under headphones and earbuds.

The type filter narrows the discovery list together with the selected log,
search, time and place. Clicking a result still opens its **Complete archive**
history, including encounters under other names and outside those filters. It
never combines different Bluetooth addresses. Wi-Fi history remains searchable;
an SSID alone is not used to classify its physical hardware as a phone or
headphones.

Existing archives prepare this derived lookup in the background. An explicit
preparation message distinguishes an unfinished lookup from a completed search
with no matches. Original recordings and observation identities are preserved.

## Search and filter the device list

Device History starts with **Bluetooth** signals. Switch to **Wi-Fi** or
**All signals** when needed. The labeled **Search** field searches
recorded addresses and names, including names used in earlier encounters. Pasting
a full address with colons, hyphens, dots or no separators finds the same canonical
address while the original search text can still match recorded names. Opening
a complete log from Logs shows all its supported protocols; opening a specific
signal selects that signal's recorded protocol.

Name searches accept multiple words in any order: `pro airpods` can match
`Sample AirPods Pro`. Every word must occur within **one recorded name**; terms
are not combined across different historical names or identifiers. Partial
addresses also work, for example `02-11-22` or `021122`, with common separators
normalized for matching.

Names are searched across the local archive for the **same recorded address and
protocol**, including when a log, time, place or trail point is selected. For
example, a signal recorded without a name in the selected log can still match
`AirPods` if another log recorded that name for the same identifier. The selected
context must still contain an observation of that identifier; a name from another
log does not place it in a recording, time or location where it was not observed.
A matching name never merges different identifiers.

Use **Ctrl+F** to focus Search, then press **Enter** or **Search** to run it
immediately. Typing also updates results after a short pause. A model such as
AirPods or Pixel matches only when that text exists in a recorded name; it is
not a cloud lookup. The visible result count and empty-state guidance distinguish
an unfinished query from no matches. Until a signal is selected, discovery gets
the available workspace; selecting a result opens its full-history detail.

The **Log** selector finds filenames as you type. **All logs** removes source,
point, time and place limits while retaining your search text, protocol and
likely-device choice. **Clear filters** also resets those choices.
Changing **Log** or choosing **All logs** clears the previously selected signal,
its counts, map and source actions, and returns to discovery. Select a result
again to open its complete history. Changing only search text, time, place or
likely type preserves the selected signal's complete archive detail.
Searching returns to the result list from an open trail or time/place editor;
the chosen constraints remain active until cleared. **Results ready** describes
the completed query, not a fresh verification of every file on disk.

The source selector, address/name search and protocol selector filter the **device
list**. Open **More filters** to add a date range, latitude/longitude and radius,
or the visible map area. Date controls and displayed times use this computer's
**local timezone**; timestamps are compared as absolute instants in the index.
Records without a timestamp cannot match an explicit time range. Records without
coordinates cannot match a place filter.

These filters answer “which identifiers were recorded here or then?” Selecting
one expands its **complete indexed history**, including encounters outside the
list's source, time and place filters. A selected identifier's counts are archive
totals. Changing the filters does not silently restrict its historical detail.
Opening a recording through **Logs → Device history** also clears the old list filters to avoid concealing that log's
signals. **Clear filters** returns the list to the entire indexed archive.

On a narrow window, the selected signal replaces the device list; **‹ Devices**
returns to the list and its log/type controls. **Ctrl+F** also returns to discovery
and focuses Search. Compact detail keeps Search visible while giving the map
and encounters more room. Where height is limited, the expanded filter editor has a
**Show results** button so controls and results remain usable without overlap.
The short-screen **Map** control switches between the map preview and encounter
list. Full-width tables and expandable detail preserve room for the search
workflow; they do not load the whole archive into memory.
Tables scroll horizontally to show the remaining columns. Hover over a source
name for its full path; **Details** includes the source path and record reference.

## Explore signals along a recorded trail

1. Choose a recording in the searchable source selector. **Browse log trail**
   opens its recorded receiver positions; it can also be collapsed when unused.
2. Click a point or choose its recorded time. Set **Radius (m)** and
   **Time window (± sec)** to define the area and interval around that point.
3. The signal table now includes only identifiers with a recorded sample inside
   that area and interval **in the selected log**. **Here** counts that scoped
   evidence; **Prior** shows other-log and record counts ending strictly before
   the selected point in other source logs.
4. Choose a signal to open its **Complete archive** history. **Previous drive**
   selects its latest independent earlier record from another source log. Earlier
   samples in this same log remain evidence too; the detail note distinguishes
   them from other logs. An exact copy of the selected log cannot create a prior
   drive or replace the prior-log jump with a same-log sample.
5. **Clear point scope** returns to browsing that log without the selected event.

The trail uses at most 1,000 actual timed positions, retaining its endpoints.
Large trails are sampled and their connecting lines are dashed; those lines do
not establish the route taken between recorded points. Missing time or GPS does
not create a trail point, although those signals remain searchable in the normal
list. Radius and time boundaries are inclusive. Earlier evidence is strictly
before the anchor time: a summary whose range overlaps that time is not counted
as an earlier completed summary. Raw observations and recorded summary samples
are reported separately. A changed source must be refreshed before its old
trail selection can be reused.

## Read the evidence correctly

- Matches use the canonical recorded address **and protocol**. Wi-Fi, BLE and
  Bluetooth classic namespaces remain separate. Names, vendors and signal
  strengths are attributes; they do not merge identities.
- An equal address does not prove one physical device or an owner. Randomized
  or locally administered addresses can change or be reused. Bluetooth address
  rotation cannot be linked across different addresses from these logs alone.
- Map points show where the **receiver heard the signal**, not a measured
  transmitter position. Missing locations stay absent; they are not plotted at
  zero coordinates. The map uses locally available map data and cached tiles.
- **Observation** means a recorded sample. **Summary** is a recorded time range
  and reported count, shown separately from sample counts. A summary range does
  not prove uninterrupted presence or invent intermediate observations.
- **Summary sample** is a separately recorded strongest/weakest sample with its
  available time and location. An absent sample time remains “Time not recorded.”
  Summary ranges themselves are not plotted as an exact-time map point.
- Visits group timestamped raw observations when consecutive samples are at most
  **10 minutes apart**. This is a browsing aid, not proof of continuous presence.
  Summary ranges do not bridge visits; unknown times are not assigned to a visit.
- Duplicate evidence is combined while retaining source references. Summary
  reported counts remain separate from unique raw observation counts. The
  record Details view exposes available provenance instead of hiding additional
  copies or conflicting recorded fields.

## Indexing, missing files and performance

The index is a local SQLite database. Opening the page for the first time starts
a background update. **Update index** checks source content, including changed
files, without reading whole files into memory. Progress and source errors appear
above the device list; hover over an error status for affected paths. **Cancel
indexing** rolls back the current refresh and leaves the previously committed
index searchable. Source recordings are unchanged. A source that cannot be read
during a completed refresh retains its previous evidence with an error marker.

After upgrading, an existing index prepares a recorded-name search cache once
in the background. Later index updates maintain it as recordings change, so
repeated name searches can use the cached names instead of scanning every
observation. Preparation is cancellable: **Cancel indexing** rolls back the
unfinished refresh and preserves previously committed history. Use **Update
index** to retry. This derived cache does not change source logs or require
reimporting them.

Automatic updates reuse unchanged file metadata. Opening an already indexed log
shows cached results immediately and checks that selected source in the
background. Explicit **Update index** verifies file contents across the library;
**Open source log** verifies the selected original against its indexed snapshot.

The page holds at most **200 table rows**, **1,000 grouped reception locations**
and **500 timeline visits** at once. Counts disclose the full result size and
map/timeline limits. Page controls retrieve later table rows. Choosing an older
displayed visit or an off-page map point loads its matching record page. Nearby
map observations may share a location marker; the record table retains their
individual source references.

**All encounters** reports the full record count and current page. Use the first,
previous, next and last controls, or enter a **Page** number, to reach any record.
The selected-encounter summary shows its timestamp, receiver coordinates when
recorded, source filename and source record. The map and timeline are bounded
previews, not limits on which encounters you can open. Missing coordinates or
time remain explicit in both the table and detail.

Queries, indexing and source verification run outside Qt's UI thread. Replaced
queries are canceled, late results are ignored, and an inactive page releases its
tables and map data after a short delay or under the app's memory budget. There
is no archive scan on each map movement or on the app's once-per-second refresh.

If an indexed file becomes unavailable, its cached evidence remains searchable
and its source is marked **missing**. Opening the original is disabled. An index
error also prevents an old snapshot from silently opening a changed file. The
source-open action verifies the actual file against its indexed content first;
update the index after a file changes. A normal file deletion therefore differs
from **Discarding a recording**, which explicitly removes that capture family's
indexed contributions. Before deleting its source files, Discard writes and
flushes a small, bounded local recovery intent. That single user-triggered
filesystem flush runs on the calling thread; all history database cleanup stays
on a worker. If saving the intent fails, Discard reports the error and leaves the
recording running. An interrupted cleanup resumes before history is served again.

The feature does not upload the archive or perform a cloud identity lookup.
Source previews are read-only; a JSONL source preview is limited to 64 KiB. No
timestamp, position or identity is inferred when the corresponding evidence is
missing.
