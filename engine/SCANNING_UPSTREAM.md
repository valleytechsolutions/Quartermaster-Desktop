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
