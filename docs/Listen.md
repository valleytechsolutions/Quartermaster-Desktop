# Radio

**Radio** is a tab of the **RTL-SDR** page (it was the Listen page before). See
[RTL-SDR](RTL-SDR.md) for the other tabs.

Hear the radio with an RTL-SDR stick: airband, weather radio, marine, family radios, the 2 m ham calling channel, FM
radio or any frequency from 24 to 1766 MHz. An RTL-SDR Blog V3, V4 or V4 Lite also reaches AM broadcast and shortwave,
from 0.5 MHz. On Linux a HackRF can be the receiver instead. Radio only receives.

## Channels

Tap a channel and it plays straight away, or press **Listen** at the top right:

| Channel | What you hear |
| --- | --- |
| Guard 121.5 | The international aircraft emergency channel, AM |
| Airband scan | Every civil airband channel from 118 to 137 MHz in turn, stopping on any voice |
| Airband | One airband channel: type your tower, approach or ATIS frequency from an airport chart |
| Weather | The seven US NOAA weather radio channels; the one near you plays |
| Marine 16 | The marine calling and distress channel |
| Marine scan | Channels 16, 9, 22A, 6, 13, 11 and 21A |
| FRS/GMRS | The 22 family radio channels walkie-talkies use |
| 2 m calling | The amateur radio 146.52 MHz calling channel |
| FM radio | Broadcast FM: type the station |
| AM broadcast | Broadcast AM: type the station in MHz, such as `1.01` for 1010 AM. See [Below 24 MHz](#below-24-mhz) |
| Custom | Any frequency and mode |

## Tune by hand

- **Frequency** in MHz: `121.5`, a list to scan such as `162.4, 162.55`, or a range with its step such as
  `118-137:25k`.
- **Mode**: AM (airband), FM (narrow: weather, marine, FRS, ham), FM broadcast (wide), USB or LSB.
- **Squelch**: silence until a signal is louder than this. A scan always has one, or it would stay on the first
  channel. Raise it if a scan stops on noise.
- **Gain**: Automatic, or a fixed gain for a strong signal or a long antenna.
- **Volume**: changes at once, while it plays.

The meter shows how loud the radio is, amber while the squelch is open. **Record** saves what you hear as a WAV file in
`~/quartermaster/listen`, and starts Radio first when it is off. Play it on the [Recordings](Recordings.md) tab.

## Below 24 MHz

An ordinary RTL-SDR stick starts at 24 MHz. These go down to 0.5 MHz:

- **RTL-SDR Blog V3**: Radio switches it to direct sampling by itself. It needs an `rtl_fm` that knows `direct2`.
- **RTL-SDR Blog V4 or V4 Lite**: they need the RTL-SDR Blog driver. Radio shows *Starting* until that driver names the
  stick, and stops with a message if it does not, because another driver would only play static.
- **HackRF** (Linux): a HackRF One from 1 MHz, a HackRF Pro from 0.1 MHz.

With several sticks connected, Radio picks the one that hears shortwave. Use a long wire antenna: the short one that comes
with a stick hears almost nothing down there. Shortwave is scanned on its own, not in one list with higher frequencies.

## When a receiver refuses

If the receiver cannot tune to a frequency or set the sample rate a mode needs, Radio stops and says so. Before 0.2.69 it
went on playing static. A scan passes over a channel it cannot tune to and carries on.

## Finding something to hear

The [Spectrum](RTL-SDR.md#spectrum) tab shows what is on the air across a band. Tap a signal there and press
**Listen at ... MHz**: Radio opens tuned to it, in the mode that band uses.

## Which stick

Radio takes a stick that nothing else is using, the last one first, so the first stays for aircraft:

- With **two or more sticks**, Radio plays on one while the other logs aircraft or hears sensors.
- With **one stick**, Radio takes it from what was using it (the Aircraft tab, a Spectrum scan, Sensors you started
  by hand, or a check of the stick), and a note says what stopped. The Aircraft tab listens again when you come back
  to it and the stick is free.
- **Not from a wardrive**: a wardrive logs aircraft with the first stick and keeps it until it ends, and starting one
  stops Radio on that stick.

## With a HackRF (Linux)

With a HackRF connected, or a PortaPack in **HRF / HackRF USB mode**, **Tune** has a **Receiver** choice. It stays on the
RTL-SDR stick until you change it, and remembers the HackRF you picked. A HackRF plays one AM or FM frequency at a time: no
scan, squelch, USB or LSB. It keeps the RTL-SDR sticks free. If aircraft are set to use the HackRF too, whichever you start
last has it. See [HackRF](HackRF.md#radio).

## Settings and tools

The stick's frequency correction and bias tee are set on the [Stick](RTL-SDR.md#stick) tab; the gain is the one in
**Tune** here.

It uses `rtl_fm` from the `rtl-sdr` package the installer adds, and plays through PulseAudio, PipeWire or ALSA,
whichever the computer has.

Listening to airband, weather, marine and amateur radio is legal in most places. Some countries restrict listening
to other services, and recording or sharing what you hear can be restricted even where listening is not.
