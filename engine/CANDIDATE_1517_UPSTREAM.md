# Changes from the Quartermaster 1.5.17 candidate

Desktop 0.2.69 selectively ports changes from official Quartermaster at
[`9a9038d`](https://github.com/valleytechsolutions/Quartermaster/pull/58), compared with
[1.5.16, `bafacc1`](https://github.com/valleytechsolutions/Quartermaster/commit/bafacc1bc3c89de818dbea4690d41476aff6fd69).
**1.5.17 was an unreleased draft when this was written.** Its remaining physical check concerns CardputerZero hardware
that Desktop does not use. Compare again when it is released. `VERSION`, licensing and attribution are unchanged.

## Integrated

| Area | Desktop behavior | Tests |
| --- | --- | --- |
| Long-drive memory | Repeated track metadata is shared, and the slots of retired visits are reused, so a long drive grows more slowly. Desktop's own live-row limits are kept. | `test_long_drive_retention_slots.py`, `test_retired_endpoint_memory.py`, `test_tracker_eviction.py` |
| Alert latency | A sweep's address conflicts are worked out once, not once per network. | `test_alert_conflict_latency.py` |
| USB rejoin | A Wi-Fi adapter that is unplugged and plugged in again is admitted afresh, and late replies for the old attachment are ignored. | `scan/test_managed_usb_rejoin.py`, `scan/test_shared_repeated_hotplug.py` |
| 6 GHz facts | Hardware and Wardrive tell an unset country from channels Linux keeps off with a country chosen, and from a driver that lists no 6 GHz channels. | `test_listen_reception.py`, `test_desktop.py` |
| Radio reception | Refused tuning or sample rate ends Radio; Blog V4 models wait for their own driver; Blog V3 direct sampling; AM broadcast. | `test_listen_reception.py` |
| HackRF Radio | Linux receive-only AM/FM through `receive-demod`. The three binaries are byte-for-byte copies from the candidate and are checked against its manifest. | `test_hackrf_listen.py`, `test_receive_demod_assets.py`, `test_receive_demod_signal.py` |

## Not integrated

| Area | Why |
| --- | --- |
| Bluetooth snapshot sharing | It assumes complete snapshots from one controller. Desktop merges several controllers, and Windows delivers event batches. |
| Cap switching, Scout, handheld updater, language packs and screens | CardputerZero hardware and interface. |
| USB startup evidence in the support report | Desktop has its own diagnostics. |

All tests use synthetic radios, processes and signals. None of this was checked on physical adapters, Blog V3/V4 sticks or a
HackRF for Desktop.
