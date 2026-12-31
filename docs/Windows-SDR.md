# Windows RTL-SDR setup

Desktop detects RTL2832U USB receivers through Windows Plug and Play, including
devices with no driver. **RTL-SDR → Stick** distinguishes a connected device,
a missing/incompatible driver, missing tools and readiness for a sample check.
The app never installs or replaces a USB driver automatically.

## Driver

1. Connect the receiver with its antenna and close other SDR software.
2. Open [Zadig](https://zadig.akeo.ie/), choose **Options → List All Devices**, and
   select the receiver. A Nooelec may appear as NESDR, RTL2838UHIDIR or
   **Bulk-In Interface (Interface 0)**.
3. Verify the selected receiver's USB ID, normally `0BDA:2838` or `0BDA:2832`.
   Select **WinUSB**, then **Install Driver** or **Replace Driver**. Install for
   that radio interface, not an unrelated device or its HID sibling.
4. Reopen Desktop and inspect **RTL-SDR → Stick**. A healthy USB driver is the
   first stage; install the tools below before running **Check**.

These receiver names and IDs follow [Nooelec's Windows setup guide](https://www.nooelec.com/store/qs).
Use the manufacturer's instructions when a model differs.

## Receive tools

Install the Windows tools separately from the Desktop executable:

| Tool | Folder under `%LOCALAPPDATA%\Quartermaster Desktop\tools` | Purpose |
| --- | --- | --- |
| [RTL-SDR Blog tools](https://github.com/rtlsdrblog/rtl-sdr-blog/releases) | `rtl-sdr` | `rtl_test`, `rtl_power`, `rtl_fm`, `rtl_adsb`, `rtl_tcp` and matching DLLs |
| [rtl_433](https://github.com/merbanan/rtl_433/releases) | `rtl_433` | Sensors, with the DLLs from its own archive |

Radio and Waterfall play their sound from the app itself, through the output
chosen in Windows. They need no player program.

Executables on PATH are also accepted. Portable installations can use a `tools`
folder beside the executable with these subfolders. For the Windows x64 app,
use x64 RTL tools and librtlsdr; its identity helper cannot load a 32-bit DLL.
Keep each tool's supplied libraries together. Restart
Desktop after adding tools, then refresh the program check on **Stick**.

For example, the final files should include
`%LOCALAPPDATA%\Quartermaster Desktop\tools\rtl-sdr\rtl_test.exe` and the matching
`rtlsdr.dll` or `librtlsdr.dll` beside it. Avoid an extra nested extraction folder.
Desktop's descriptor helper loads that adjacent library; copying only the EXE
or putting an unrelated DLL in `_internal` does not complete the setup.

Use **Check** after installing the driver and tools. This deliberately opens the
selected receiver for a bounded sample test. Stop other SDR programs first.
Then open Spectrum, Radio, Sensors or Aircraft to test the intended use.

RTL-SDR Blog V4 and V4 Lite require model-compatible libraries. Their check
reports are separate: a V4 announcement does not confirm a V4 Lite driver.
Different programs can ship different librtlsdr versions, so updating one
program's library does not update all of them.

## Diagnose the stage that failed

| What you see | What it establishes | Next step |
| --- | --- | --- |
| Receiver absent from Windows and Desktop | No usable USB enumeration yet. | Check the cable, port, power and Windows Device Manager. |
| Receiver listed, driver missing / Code 28 | Windows sees USB hardware but has no installed driver. | Install the correct receiver interface driver. |
| Driver ready, tools missing | USB driver is present; reception programs are absent. | Install the tool archive and its DLLs in a supported folder. |
| Descriptor check fails or receiver is busy | The selected library cannot access or uniquely identify the receiver. | Close other SDR software, verify matching libraries and refresh. |
| Ambiguous serials | More than one receiver could match the selection. | Test with one connected receiver; do not guess by Windows enumeration order. |
| Sample check passes, Radio has no sound | Sample reception works; playback is a separate path. | Check the output device chosen in Windows, the app in the Windows volume mixer, mute, squelch and a known local broadcast frequency. |
| Receiver is assigned to a wardrive | Desktop is preserving its active recording owner. | Stop that recording or use a second receiver. |

Keep the Stick status and tool names with a bug report. Remove private paths,
location data and account credentials before sharing logs.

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
