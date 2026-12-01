# Radio

**Radio** is a tab of the **ADS-B** page (it was the Listen page before). See
[ADS-B and the RTL-SDR toolkit](RTL-SDR.md) for the other tabs.

Hear the radio with an RTL-SDR stick: airband, weather radio, marine, family radios, the 2 m ham calling channel, FM
radio or any frequency from 24 to 1766 MHz. It only receives: an RTL-SDR stick cannot transmit.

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
`~/quartermaster/listen`; **Open folder** shows them.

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

The stick's frequency correction and bias tee are set on the [Stick](RTL-SDR.md#stick) tab; the gain is the one in
**Tune** here.

It uses `rtl_fm` from the `rtl-sdr` package the installer adds, and plays through PulseAudio, PipeWire or ALSA,
whichever the computer has.

Listening to airband, weather, marine and amateur radio is legal in most places. Some countries restrict listening
to other services, and recording or sharing what you hear can be restricted even where listening is not.
