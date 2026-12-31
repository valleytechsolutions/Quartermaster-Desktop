# Windows RTL-SDR setup

Desktop detects RTL2832U USB receivers through Windows Plug and Play, including
devices with no driver. **RTL-SDR → Stick** distinguishes a connected device,
a missing/incompatible driver, missing tools and readiness for a sample check.
The app never installs or replaces a USB driver automatically.

## Driver

For a Nooelec NESDR, follow the [manufacturer's Windows instructions](https://www.nooelec.com/store/qs).
In [Zadig](https://zadig.akeo.ie/), select the receiver and verify its USB ID,
normally `0BDA:2838` or `0BDA:2832`. Select **WinUSB** for the radio interface.
Composite receivers use **Interface 0**. Other USB devices keep their own drivers.
Windows error 28 means the device has no installed driver. A healthy driver
entry establishes USB readiness; use **Check** to verify samples.

## Receive tools

Install the Windows tools separately from the Desktop executable:

| Tool | Folder under `%LOCALAPPDATA%\Quartermaster Desktop\tools` | Purpose |
| --- | --- | --- |
| [RTL-SDR Blog tools](https://github.com/rtlsdrblog/rtl-sdr-blog/releases) | `rtl-sdr` | `rtl_test`, `rtl_power`, `rtl_fm`, `rtl_adsb` and matching DLLs |
| [rtl_433](https://github.com/merbanan/rtl_433/releases) | `rtl_433` | Sensors, with the DLLs from its own archive |
| [FFmpeg/ffplay](https://ffmpeg.org/download.html) | `ffmpeg\bin` | Radio speaker playback |

Executables on PATH are also accepted. Portable installations can use a `tools`
folder beside the executable with these subfolders. Use binaries for your
system architecture and keep each tool's supplied libraries together. Restart
Desktop after adding tools, then refresh the program check on **Stick**.

RTL-SDR Blog V4 and V4 Lite require model-compatible libraries. Their check
reports are separate: a V4 announcement does not confirm a V4 Lite driver.
Different programs can ship different librtlsdr versions, so updating one
program's library does not update all of them.

## Receiver identity and ownership

Windows PnP order is not the RTL library's device order. Desktop obtains the
library's USB identities asynchronously in an isolated helper and preserves
exact serial spelling. The helper reads descriptors without starting reception.
Tools select the checked identity. Ambiguous serials require a single attached
receiver or unique serials; the app does not reprogram them. Changed attachments
cancel a pending start. Check, Spectrum, Radio, Sensors and Aircraft retain their
shared ownership rules.

Aircraft supports native Windows RTL-SDR tools. Shutdown terminates and reaps
the decoder process. Ordinary GNSS positioning is still needed for geolocated
wardrive exports; aircraft reception does not supply the host's position.

**Mute speaker** changes playback only. Reception, signal metering, tuning,
volume preference and WAV recording continue. Unmute restores the chosen volume.

## Other receivers

ADSBee USB is an explicit experimental aircraft source with a separate serial
selection and exclusive session. Keep the host GPS separate. HackRF can be
identified on Windows, but the current native HackRF transport remains Linux-only.
Discovery and simulation do not establish physical acceptance for an untested model.

See [receiver provenance](../engine/RECEIVER_UPSTREAM.md), [HackRF](HackRF.md),
and [RTL-SDR](RTL-SDR.md) for platform boundaries and shared ownership details.
