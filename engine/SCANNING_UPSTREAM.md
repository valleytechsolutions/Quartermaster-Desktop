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
