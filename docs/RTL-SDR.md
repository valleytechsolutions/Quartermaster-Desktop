# ADS-B and the RTL-SDR toolkit

![Spectrum](screenshots/spectrum.png)

Everything an RTL-SDR stick does is on one page, **ADS-B** in the side bar, with a tab for each tool:

| Tab | What it does |
| --- | --- |
| [Aircraft](Aircraft.md) | The live map of the planes the stick hears on 1090 MHz. |
| [Radio](Listen.md) | Hear airband, weather radio, marine, family radios, ham and FM, scan and record. |
| [Spectrum](#spectrum) | See what is on the air across a band: a chart, the peaks held, a waterfall and the strongest signals. |
| [Sensors](Sensors.md) | Tyre pressure sensors, weather stations, meters and remotes, and the **Car following you?** alert. |
| [Stick](#stick) | Which sticks are plugged in and what each is doing, a check of the stick, its frequency error, and the settings every tool uses. |

A tab has a green dot while its tool is running, and so has **ADS-B** in the side bar. The page opens on the tab you
used last. Each tab has its own buttons at the top right (Listen, Scan, Check and so on).

It only receives. An RTL-SDR stick cannot transmit, and nothing here tries to.

## One stick does one thing at a time

The line under the tabs says how many sticks are plugged in and what each is doing, for example
`2 RTL-SDR sticks · stick 1: the wardrive, logging aircraft · stick 2: Spectrum`.

- **A free stick is used first**, and the last one of them, so the first stays free for aircraft.
- **With no stick free, the tool you start last gets it**, and what had it stops. A note at the bottom says what
  stopped. So with one stick, pressing Scan on Spectrum stops Radio, and pressing Listen on Radio stops the scan.
  Nothing stops for a tool whose program is not installed: it says how to install it, and what ran goes on.
- **A wardrive keeps its sticks until it ends**: the one it logs aircraft with, and the one it hears sensors with.
  Nothing takes those, and the tool you tried says so. A second stick lets you use the other tools while you drive.
- **Starting a wardrive takes the first stick for aircraft** (with ADS-B on or on Auto in Settings): Radio, a scan,
  a check or Sensors you started by hand on that stick stop for it. The same goes when you pull one of two sticks
  during a wardrive and a tool of yours is left on the only one: it stops, and the wardrive logs aircraft with it.
- **Aircraft are always heard with the first stick.** The Aircraft tab listens by itself when you open it, if that
  stick is free and you did not press **Stop listening**. It never takes the stick from another tool that way; press
  **Listen** on it and it does.

Two sticks cover most uses: aircraft on the first, and Radio, Spectrum or Sensors on the second.

## Spectrum

Pick a band and press **Scan**. The stick steps across the band with `rtl_power`, about one sweep a second for a
narrow band and slower for a wide one.

- **The chart** shows the last sweep, filled, with the frequency along the bottom and the level in dB up the side. The
  thin line above it is the strongest each frequency has been since you started: a signal that was there for a moment
  stays on it. **Reset peaks** starts that line again.
- **The waterfall** under it is the last 120 sweeps, about two minutes of a narrow band, the newest on top. A station
  that is always there is a solid stripe; a voice channel that comes and goes is a broken one.
- **Strongest** lists up to eight signals that stand 6 dB or more above the noise floor, the strongest first, with how
  far above it each is. The floor is the level most of the band sits at.
- **Tap a signal** in the list or on the chart to mark it, then press **Listen at ... MHz** (or double tap): the scan
  stops, and the Radio tab opens tuned to it, in the mode that band uses (AM for airband, FM for marine, and so on) and
  on the nearest channel of that band.
- **Save** writes the sweep now and the peaks held to `~/quartermaster/spectrum/spectrum_<time>.csv`, one row for each
  frequency: `frequency_mhz, db, peak_db`.

The bands: FM radio, Airband, 2 m ham, Marine VHF, Weather, 70 cm ham, 433 MHz ISM, FRS / GMRS, 868 MHz ISM, 915 MHz
ISM and ADS-B 1090. **Your own start and end** takes any range from 24 to 1766 MHz, at most 500 MHz apart. A band is cut into
at most 600 slices, so a wide band shows less detail than a narrow one; scan wide to find where something is, then
narrow to look at it. A look wider than 300 MHz is measured in whole 1 MHz slices and ends on a whole one.

A band of the list is measured more finely than it is drawn, at half its channel spacing or better, so that
**Listen at** names the channel a signal is on and not the one beside it. In your own range the frequency is good to
about one slice.

If the stick is pulled out while it scans, the scan stops and says so.

**Gain** is Automatic unless you pick a value. Less gain helps beside a strong transmitter, which otherwise shows up
as false signals all over the chart.

The levels are relative, not calibrated: use them to compare signals with each other and with the floor. The 1090 MHz
band shows whether planes are being received at all; they send data, not sound, so there is nothing to listen to
there.

## Stick

![Stick](screenshots/stick.png)

**Sticks** lists each stick with its name, USB port and what it is doing now.

**Check** (top right) listens for four seconds with `rtl_test` and says, in plain words:

- which tuner the stick has (R820T, R828D and so on) and the gains it offers;
- whether samples were lost on the way to the computer. Once, right at the start, is common and harmless. If it goes
  on, use another USB port or a shorter cable, without a hub;
- or why the stick could not be opened: another program has it, the TV driver of the system took it, or your user may
  not use it yet. Each comes with what to do;
- or that the stick opens but no tuner was found on it, so it cannot tune to anything.

With more than one stick, pick the one to check in the box beside the title. A check takes the stick from whatever tab
was using it, but not from a wardrive.

**Measure the frequency error.** Every stick's clock runs a little fast or slow, so everything it tunes is a little
off, by so many parts per million (ppm). **Measure** compares it with the computer's clock for up to two minutes; the
number settles as it runs, and **Stop** ends it early. **Use this correction** puts the result in the setting below.
It is offered after a run of a minute or more in which no samples were lost: a shorter run has not settled, and lost
samples make the figure wrong. A stick with a TCXO (RTL-SDR Blog V3 and V4, Nooelec NESDR SMArt) reads close to 0 and
needs none. It is a rough measure: good enough to put a narrow channel where it belongs, not a laboratory figure.

**Settings for every tool:**

| Setting | What it does |
| --- | --- |
| Frequency correction | The stick's error in ppm, from -200 to 200. Aircraft, Radio, Spectrum and Sensors all tune that much the other way. |
| Gain for aircraft | How much the stick amplifies while it listens for aircraft: Automatic, Maximum (49.6 dB) or one of the stick's own steps. Maximum hears the furthest planes with a small antenna; less helps when a strong signal nearby drowns the rest. Radio and Spectrum have a gain of their own. |
| Bias tee | Puts 4.5 V on the antenna lead to feed an amplifier (LNA) at the antenna. Off unless you turn it on. |

A change is used the next time a tool starts: stop what is running and start it again. A wardrive's aircraft receiver
picks it up at the next drive. When the system already runs its own `readsb` or `dump1090`, aircraft are read from
that, and its gain is set in its own configuration, not here.

### The bias tee

The switch is only shown when the installed `rtl_adsb` or `rtl_fm` lists the option that switches a bias tee on
(`-T`); older versions of the rtl-sdr programs do not have it. It is for sticks that have a bias tee, such as the
RTL-SDR Blog V3 and V4. Each tool is only given the option if its own program lists it.

**Leave it off with a plain antenna.** It puts 4.5 V on the centre of the antenna lead. An antenna that is a short
circuit to DC (many are) can damage the stick or trip its protection. Turn it on only for an amplifier or an active
antenna that is made to be fed this way.

Turning it off stops the tools from switching it on again. Some drivers leave the power on after a tool ends, so
unplug the stick to be sure it is gone.

### Programs

The last card says which programs are installed and what each is for:

| Program | Used by |
| --- | --- |
| `rtl_adsb` | Aircraft |
| `rtl_fm` | Radio |
| `rtl_power` | Spectrum |
| `rtl_433` | Sensors |
| `rtl_test` | Checking the stick |
| `readsb` or `dump1090` | Aircraft, when the system already runs one (optional) |

The installer adds them. If one is missing, the card shows the line that installs them, with a **Copy** button:

    sudo apt install rtl-sdr rtl-433      # Fedora: sudo dnf install rtl-sdr (rtl_433 is built from source)

## What is written to disk

| What | Where |
| --- | --- |
| A saved spectrum | `~/quartermaster/spectrum/spectrum_<time>.csv` |
| Radio recordings | `~/quartermaster/listen/` (WAV) |
| Sensors heard | `~/quartermaster/sensors/sensors_<time>.jsonl` |
| Aircraft a wardrive logs | With the drive's other logs. See [Logs and uploads](Logs-and-uploads.md). |

A check and a measurement write nothing. Nothing on this page is uploaded by itself.
