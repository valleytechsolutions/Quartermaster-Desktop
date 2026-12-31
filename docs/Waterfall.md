# Waterfall

![Waterfall](screenshots/waterfall.png)

**Waterfall** is a tab of the **RTL-SDR** page: a live receiver in the style of SDR++. It shows everything the stick
sees at once, about 2.4 MHz of the band, 25 times a second, and plays the signal you click. See
[RTL-SDR](RTL-SDR.md) for the other tabs. It only receives.

Press **Start** at the top right. The spectrum is on top, the frequency scale under it, and the waterfall below, the
newest line first. **Controls** hides or shows the panel beside them (under them on an upright screen), and **Mute**
silences the sound while everything goes on.

It needs `rtl_tcp`, which comes with the same package as the other stick programs (`rtl-sdr`; on Windows it is
`rtl_tcp.exe`, see [Windows SDR setup](Windows-SDR.md)). The **Stick** tab says if it is missing.

## Tuning

| To | Do |
| --- | --- |
| Hear a signal | Click it, in the spectrum or in the waterfall |
| Move along | Drag the tuned channel, turn the wheel, or press the left and right arrow keys (with Shift, ten steps) |
| Change the bandwidth | Drag an edge of the marked channel, or use **Bandwidth** |
| Look further up or down the band | Drag the frequency scale. At the end of what the stick sees, the stick moves along |
| Zoom | Turn the wheel over the frequency scale, or with Ctrl anywhere; the + and - keys; two fingers on a touch screen |
| Set one digit | Turn the wheel over it in the big frequency, or tap its upper or lower half |
| Type a frequency | Double click the big frequency, in MHz |

A click lands on the nearest **Tuning step**. **Pick the mode by band** takes the mode a band uses as you tune into it:
AM in the airband, wide FM for radio stations, and so on.

The **Tune** section has the modes: NFM, WFM, AM, USB, LSB, DSB and CW. **Squelch just above the noise** sets the squelch
from what is there now, so tune to a quiet place first. **Noise reduction** turns down steady hiss behind a voice.

An FM station plays in stereo when it is strong enough, and the name, programme type and text it sends (RDS) show
under the frequency. On narrow FM the line names the tone (CTCSS) a repeater or a radio sends.

## The picture

**View** has the zoom, the colours, the detail (FFT size), the speed of the waterfall, smoothing and the held peaks. The
levels set themselves; untick **Set the levels automatically** to choose the strongest and the weakest shown. The coloured strip
names the bands, after the United States band plan.

The levels are relative, not calibrated.

## Frequencies you keep

**List** starts with common channels: the air emergency channel, weather radio, marine, ham calling channels and
FRS / GMRS. **Keep this frequency** adds the one you are on, with its mode and bandwidth. They show as flags on the
spectrum; tap one to go there. **Import** reads the frequency manager file of SDR++, and **Export** writes one it can
import. The list is kept in `~/quartermaster/spectrum/bookmarks.json`.

## Scan

![Scanning the airband](screenshots/waterfall-scan.png)

Pick a band, your list or a range of your own and press **Start scan**. It checks every channel in view at once instead
of one after the other, so it goes through the airband in a moment. It stops on a signal that stands out of the noise by as much as you set,
plays it, waits for a reply, and goes on. A carrier
with nothing on it, often the stick's own clock (120.0 and 122.4 MHz in the airband), is left after four seconds, and
**Longest stay** says how long to stay on a signal that does not end. Both are passed over for two minutes, or until they end. **Skip** leaves a signal, and **Lock out** keeps the scan from stopping there
again. What it heard is listed with the time, how long and how strong; tap a line to go back to it.

## Recording

**Record** at the top right keeps what you hear, and starts the receiver first when it is off. The **Record** section of
the controls has more:

- **Record sound** keeps what you hear as a WAV file. **Leave out the silence** records only while the squelch is open,
  which suits a scan.
- **A file for each signal** starts a new recording each time the squelch opens and names it after its frequency. With a
  scan, every call it stops on is kept by itself. A signal ends after 1.5 seconds of silence, the hiss at its end is left out, and clicks under half a second
  are not kept. It counts from the next time you press Record.
- **Record everything (IQ)** keeps all the stick sees. Play it here later and tune around in it as if it were live, or
  open it in SDR++ and other programs. It is large, about 580 MB a minute at 2.4 MHz. It stops by itself before the file reaches
  4 GB or the disk has less than 1 GB left.

Find, play and name them on the [Recordings](Recordings.md) tab. The files are in `~/quartermaster/listen`.

## Source

- **Gain** is automatic unless you pick a value. Turn it down when strong stations appear where there are none.
- **Width of the view** is the sample rate. A smaller one needs less of the computer. Above 2.4 MHz, sticks begin to
  lose samples.
- **Frequency correction** is the same setting as on the Stick tab, and it works at once: turn it until a station you
  know sits exactly on its frequency.
- **Stick on another computer** plays a stick that is plugged in elsewhere. Run `rtl_tcp -a 0.0.0.0` there and type
  that computer's address. rtl_tcp has no password, so do this only on a network you trust.

## With the other tabs

The Waterfall follows [the rules for sharing sticks](RTL-SDR.md#one-stick-does-one-thing-at-a-time). In **Spectrum**,
pick a signal and press **Waterfall** to open it here.

It goes on playing while you look at another page, and then only works out the sound.
