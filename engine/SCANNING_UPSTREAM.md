# Scanning components

The general vendored engine baseline remains recorded in `VERSION`.
Managed scanning components were selectively updated from
[Quartermaster's 1.5.14 development branch](https://github.com/valleytechsolutions/Quartermaster/pull/53)
at commit [`7e62a0d164692cf661c996e0d67aed86d14e32ca`](https://github.com/valleytechsolutions/Quartermaster/tree/7e62a0d164692cf661c996e0d67aed86d14e32ca).
This is a development snapshot, not a claim that the entire Desktop engine is 1.5.14.
The upstream and Desktop GPL-3.0 licenses remain in place.

The branch was rechecked at
[`e0f830b1cbc6ac6da791d52635583ec066d870a3`](https://github.com/valleytechsolutions/Quartermaster/commit/e0f830b1cbc6ac6da791d52635583ec066d870a3).
Its subsequent changes concern device UI imports and image/package checks. The scanning
components selected here are unchanged at that newer head.

Imported components are in `quartermaster/radio/` and `quartermaster/system/`.
They include channel allocation, bounded history, scan receipts, managed USB leases,
NetworkManager autoconnect protection, recovery, scan health and channel status.
`packaging/radiod.py` supplies the matching helper protocol. Tests in `tests/scan/`
include the corresponding upstream unit tests with local import paths and explicit
POSIX skips where needed.

Desktop integration lives in `quartermaster/scan_coordinator.py`. It selects the
shared scanner for the standard Linux backend when Deep scan and Direct scans are
off. Windows, custom backends and the existing monitor path retain their backends.
Generic ESP32 nodes remain independent in this integration. No Scout device support
or handheld screens were imported.

Desktop adaptations to the imported files are deliberately small.

- The shared fleet recognizes kernel interface incarnations as well as physical IDs.
- The isolated autoconnect worker adds the vendored engine directory to its import path.
- The helper accepts 36 bounded client sessions so each of up to 32 USB participants
  can hold its own lease with room for inventory and settings queries. The execution
  limit stays at four simultaneous scans. Desktop queues additional scanner work.
- The helper retains Desktop's existing `set_country` command, including argument
  validation and refusal to replace an already selected system country.
- The `system` package exposes the existing Desktop fault recorder.

Desktop-specific discovery additions retain exact enabled frequencies, stable physical
identities, ambiguous identity detection and kernel interface indexes. Existing Windows
discovery and 6 GHz country diagnostics remain in place.

The legacy `tools/sync-engine.sh` copies a flat upstream package. Use a reviewed
selective update for this modular snapshot. A future full engine migration must preserve
the integrations above and the existing Desktop helper patches.

## 1.5.15 selective update

The next review used official main at
[`e10ce39b8490aa41be4d79c995aa529c1744f6cc`](https://github.com/valleytechsolutions/Quartermaster/commit/e10ce39b8490aa41be4d79c995aa529c1744f6cc).
The matching release-development head `9bc1ea5c03e5a8577b4aabfac23984e411709c22`
is its parent; it does not contain a newer unpublished application update.

This update imports the scan-trigger/completion/result failure phases, bounded
completion-event tail handling, a single bounded retry of a completed scan's
read-only results, and result ownership checks after stop or interface reuse.
An accepted scan trigger is never repeated by that recovery path. Independent
internal-radio activity is explained separately from missing controlled coverage;
expired, failed or disabled internal activity cannot retain that explanation.

The helper still permits 36 client sessions and at most four simultaneous scan
commands. Desktop's scheduler queues work for additional managed adapters.
Desktop's country initialization command and its argument checks remain present.

Compatible legacy-parser changes from
[Desktop PR #71](https://github.com/valleytechsolutions/Quartermaster-Desktop/pull/71)
were reviewed separately: stale dump blocks and irrelevant lines are skipped,
the previous read contributes a bounded 25-second freshness window, observed
age is passed to GPS placement, and an interface-down error is visible. The
5935 MHz channel-2 and 4.9 GHz mappings are retained; the latter is also applied
to the modular parser. These mappings describe received observations and do not
enable frequencies prohibited by the operating system.

The older proposal to run sixteen helper scans at once is superseded by the
current bounded scheduler. Its GPS-gap interpolation is superseded by optional
local recording without coordinates. No guessed position is admitted to a
WiGLE row by that workflow. See [PARITY.md](PARITY.md) for the complete reviewed
feature inventory and remaining migration work.

## 1.5.16 allocation review

Official `main` was checked again at
[`bafacc1bc3c89de818dbea4690d41476aff6fd69`](https://github.com/valleytechsolutions/Quartermaster/commit/bafacc1bc3c89de818dbea4690d41476aff6fd69).
After normalizing line endings, Desktop's `work_plan.py`, `shared_scan.py`,
`selected_scan.py`, `allocation.py`, `managed_scan.py`, `channel_priority.py`,
`helper_client.py`, `nm_scan.py` and `scan_roles.py` match that official snapshot.
The Desktop wrapper retains its four-scan execution budget, asynchronous cleanup,
hotplug refresh and Power guard coordination.

For eligible Linux managed USB adapters, each enabled frequency has one assigned
owner after a handoff settles. Assignments respect each adapter's available bands;
an empty share is idle, and unsupported channels remain visibly uncovered.
Adding or removing adapters replans these shares. The regression suite also
exercises repeated mixed-band hotplug from one to nine managed USB radios and
back, checking exact coverage and disjoint settled shares after each change.

This guarantee has specific boundaries:

- Startup and handoffs deliberately expand replacement coverage before reducing
  the previous owner's work. Temporary overlap during that transition preserves
  coverage until fresh, matching completion receipts arrive.
- Built-in NetworkManager radios keep their independent application scans and
  internet connection. They are not included in the disjoint USB ownership claim.
- Windows WLAN controls its scan channels; Desktop reports that backend as
  independent and cannot promise the Linux frequency partition on Windows.
- Deep scan and Direct scans retain their existing separate paths. The
  **Shared USB coverage** profile on Linux used the managed USB partition; it has
  since become the shared pool below.
- Generic ESP nodes are still independent in this Desktop integration. Their
  presence does not silently remove channels from managed USB coverage.

Simulated allocation and helper tests establish scheduling behavior, not physical
RF coverage. Physical Linux multi-adapter hotplug and sustained reception still
need hardware acceptance.

## Shared pool (0.2.78)

With Direct scans on, `bursts.py` and `radio/channel_conductor.py` replace fixed shares on Linux. They are Desktop
additions, not taken from upstream. The helper gained a `burst` command (feature `burst_v1`) that starts one
nl80211 scan of up to 64 listed frequencies; results, events and channel lists are read without privileges by
`radio/nl80211.py`. The fixed-share path reviewed above remains for when Direct scans and Deep scan are off. The ideas
of weighting channels by what they yield and of visiting 6 GHz from what other bands advertise are common practice;
no code from other scanners was used.
