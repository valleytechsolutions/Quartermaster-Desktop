# HackRF reception on Linux

A HackRF can receive aircraft or play [Radio](#radio). Both only receive.

## Aircraft

Aircraft can use a HackRF or a PortaPack in **HRF / HackRF USB mode** for receive-only 1090 MHz ADS-B. It is an explicit, experimental choice. **Auto (RTL-SDR or system feed)** remains the default.

1. Install `hackrf_transfer` and a compatible FlightAware `dump1090-fa` or `dump1090` executable using the packages or build instructions for your Linux distribution. The decoder must support `--ifile -`, `--iformat UC8`, `--raw` and `--no-fix`. The app checks their help/version output when listening starts; it does not start either program just to show the settings.
2. Connect a 1090 MHz antenna and the HackRF by USB. Select HRF mode on a PortaPack. The distribution's HackRF udev rules must allow the desktop user to access the device; restart the app after changing group membership. Close other programs using that receiver.
3. Open **RTL-SDR → Stick → Aircraft → Receiver for aircraft** and choose **HackRF / PortaPack HRF (experimental)**. Pick its USB serial if more than one is connected. A saved receiver stays selected when disconnected; the app does not substitute another unit. **Only connected HackRF** requires exactly one matching device and pins its serial for the current session.
4. Open **Aircraft** and press **Listen**. For a wardrive, keep **Aircraft (ADS-B)** set to Auto or On in Settings. Auto starts when the selected device is present and follows it if it is connected during a drive. Stop Aircraft and the wardrive before changing the receiver or serial.

The wardrive and Aircraft tab share one receiver. Aircraft use the existing journal, map, raw-frame captures and WDGWars/Wardrift aircraft logs. Unplugging or leaving HRF mode stops both child programs while preserving the session's accepted aircraft. Reconnecting the same serial resumes reception. Closing the viewer leaves the wardrive recording; stopping a drive drains its accepted final frames before saving.

HackRF does not reserve an RTL-SDR stick. Spectrum and Sensors continue to use RTL-SDR under their usual ownership rules, and so does Radio unless a HackRF is chosen there. The RTL-SDR gain, correction and bias-tee controls do not change HackRF. Windows retains its existing behavior; native HackRF USB reception is available only on Linux.

The compatibility path reads signed 8-bit IQ at **2.4 MS/s**, converts every byte to unsigned IQ in bounded pipes, and passes it directly to the decoder. No IQ file or network listener is created. The radio is fixed at 1090 MHz, with the RF amplifier and antenna power off and LNA/VGA gains of 32 dB. HackRF recommends higher hardware sample rates; sensitivity at this lower compatibility rate has not been established by the application tests.

The status distinguishes a missing device, missing or incompatible tools, USB permission denial, another program owning the device and a receiver/decoder failure. A failed start retries after a delay. The per-serial lock prevents simultaneous Quartermaster sessions under the same user from opening the same receiver; other applications still depend on libusb's exclusive device access.

Automated tests cover byte conversion, bounded pipes, process cleanup, USB identity, viewer sharing and log preservation with synthetic input. Physical reception still needs acceptance on each host: confirm aircraft appear on a known-good 1090 MHz antenna, save and reopen a wardrive log, unplug/reconnect the receiver, and confirm another RTL-SDR tool can continue alongside it. CPU load, USB power and sustained sensitivity must be measured on the actual host.

## Radio

Choose the HackRF under **Tune > Receiver** on the [Radio](Listen.md#with-a-hackrf-linux) tab. This choice is separate from
the aircraft receiver. It needs `hackrf_transfer` and the udev rules above, but no aircraft decoder.

| | |
| --- | --- |
| Modes | AM, FM (narrow) and FM broadcast, one frequency at a time |
| Range | HackRF One from 1 MHz, HackRF Pro from 0.1 MHz, both to 5999.75 MHz |
| Computers | Linux on x86_64, 64-bit ARM and 32-bit ARMv7 |
| Radio settings | 8 MS/s; RF amplifier and antenna power always off; Gain sets the LNA and VGA stages |

`hackrf_transfer` sends its samples to `receive-demod`, a small program that ships with the app and turns them into sound.
Its C source is in `qmdesk/native`, and the app checks the program against its published SHA-256 before running it. If the
check fails, Radio says that the helper is unavailable; reinstall the app.

One HackRF does one job at a time. Starting aircraft on it stops Radio, and starting Radio stops the Aircraft tab, but Radio
never takes it from a wardrive.

Automated tests cover the commands, generated AM and FM signals, ownership, unplugging and cleanup. Desktop's Radio has not
been tried with a physical HackRF.
