# Shared USB scanning

On Linux, managed USB Wi-Fi scans divide enabled frequencies between eligible adapters.
The allocator considers each radio's supported 2.4, 5 and 6 GHz frequencies and the
channels currently enabled by the kernel. A steady shared plan assigns each frequency
to one controlled USB radio. Radios with no assigned work idle without requesting a
full scan.

Stop Wardrive and Recon, then choose **Settings → Scan profile → Use shared coverage**.
This selects all adapters and all retained bands, removes the pause between sweeps,
and turns Deep scan and Direct scans off. The saved Monitor adapter choice and the
Adaptive wardriving preference remain saved. The usual managed scan defaults also
enable coordination automatically.

This requires the matching updated Linux radio helper and NetworkManager. When
testing a local checkout, run that checkout's `./install.sh` on the Linux test system
to install its engine and helper together. An older installed helper cannot execute
the new exclusive scan protocol. If ownership cannot be established, status reports
the pending or fallback state. Independent fallback scans can overlap.

The drive's radio status lists assigned channel counts and bands. It distinguishes
active sharing, idle radios, handoffs, restoration and unavailable coverage. Hover over
the radio status for the per-adapter details.

**Adaptive wardriving** uses a bounded background sample of recent completed local
wardrives. Popular-channel visits stay within each adapter's assigned share. Full-share
sweeps continue, and only a completed full-share sweep can confirm a handoff. History
reading is cancellable and does not parse logs on the UI thread.

Adapters can be added or removed during scanning. Ownership is tied to the physical
radio and its current kernel interface incarnation. Late results from a retired radio
cannot confirm a new radio's channel share. A handoff briefly expands coverage before
reducing the previous share. That temporary overlap avoids dropping a channel during
the transition.

There are several limits to the no-overlap guarantee.

- Built-in Wi-Fi keeps its independent NetworkManager scans and internet connection.
  It can hear the same channels as USB radios and does not reserve their channel shares.
- Deep scan and Direct scans use the existing scan path. Enable Shared USB coverage to
  use the coordinated managed path. Monitor choices are never silently changed on startup.
- Windows' native WLAN scan API does not expose a frequency-list parameter. Desktop
  therefore continues to use independent Windows scans and does not claim disjoint
  channel ownership there. It uses every adapter and spreads the starts of their sweeps,
  so that they do not sweep in step. Which channels each one visits, and when, stays with
  Windows and the driver. See [Microsoft's WlanScan documentation](https://learn.microsoft.com/en-us/windows/win32/api/wlanapi/nf-wlanapi-wlanscan).
- Existing generic ESP32 nodes scan independently in this Desktop integration.
- Scheduling receipts establish what the scanner completed. They do not establish
  real-world RF reception or guarantee that every nearby network was heard.

The helper allows separate lease connections for multiple radios while Desktop limits
execution to four simultaneous USB scan calls. Additional adapters wait for capacity.
Radio tuning uses the same lease as the scan, and Power guard can still ease tuning.
Stalled USB link recovery has a cooldown and attempt limit. A fresh full sweep is
required before the radio can rejoin the shared plan.

Stopping a drive fences late results immediately. Driver shutdown and ownership
restoration run away from the UI. Journals and exclusive leases prevent unresolved
cleanup from being treated as successful restoration.

This is an opt-in feature with automated Linux validation. Physical acceptance remains
open: use the installed helper and two or more USB adapters, including mixed-band
adapters, unplug/replug, a connected built-in radio, Adaptive wardriving, stopping and
restarting, and suspend/resume. Automated fake-radio tests do not replace those checks
or an overnight drive soak.

`python tools/scan-soak.py --minutes 60 --report scan-soak.json` runs a bounded,
repeatable simulated-radio soak. It exercises eight USB adapters, independent internal
Wi-Fi, changing interface identities, handoffs, scan failure, repeated start/stop and
worker cleanup. The report records resident memory, thread counts, CPU time and the
number of recording/topology cycles. It explicitly identifies the radios as simulated.

For unattended testing, the **Scan stability** workflow's `overnight` profile runs two
consecutive four-hour Linux segments. Each segment uses a fresh runner: this is eight
hours of CI coverage, with a four-hour continuous-process memory-growth window.
GitHub-hosted jobs have a six-hour limit. A local
`python -X faulthandler tools/scan-soak.py --minutes 480 --report scan-soak.json` runs
one continuous eight-hour process on Linux or Windows. Keep the computer awake.
The harness checkpoints its report every minute, records failure details, and rejects
execution gaps of two minutes or more rather than counting a suspended interval as
successful continuous testing. Reports left as `running` indicate an incomplete run.
