# How the Wi-Fi channels are shared

On Linux every Wi-Fi adapter in a wardrive draws from one pool of channels. When an adapter is free it takes a
slice: the channels where a second of scanning should find the most new networks right now, and that no other adapter
is on. So no two adapters that share the pool visit the same channel at once, and plugging an adapter
in or out changes only how soon every channel comes round again.

Turn on **Direct scans** in Settings (on in **Maximum coverage**, and switched on for installs that used the older
Shared USB coverage). It needs the radio helper that `install.sh` and the app's **Update** button put in
place. An older helper still works for USB adapters, but leaves a built-in one on its own.

## What decides where an adapter goes

- **Busy channels come round more often.** How often follows from how long a visit takes and how many new networks
  turn up there. It starts from where access points usually are and is learned during the drive.
- **The adapter's own pace.** The app measures how long each adapter takes to start a scan and how long it stays on a
  channel. One that starts at once gets a channel or a few at a time. One that needs longer gets more in one go, so
  less of its time is spent starting.
- **How fast you drive.** On a fast road an access point is out of range in seconds, so the channels where most of
  them are come round sooner. On foot there is time for the quiet ones. Without a GPS fix the last speed counts.
- **No channel is forgotten.** Every channel your adapters may use is visited at least about every 75 seconds,
  however quiet it is, and most of them far more often.
- **6 GHz on tri-band adapters.** 6 GHz channels are in the same pool. When a 2.4 or 5 GHz access point names one on
  6 GHz that nobody has heard yet, its channel is moved forward.
- **A channel that cannot be used stands alone.** If the driver refuses a slice, it is halved until the one refused
  channel is found. The others carry on, and that one is tried again from time to time.
- **The country.** With no country set, Linux switches 6 GHz and other channels off. The app hands your country from
  Settings to Linux when it finds it in that state, also after an adapter is plugged in again. Linux can also
  drop your country during a drive, once the network that announced it is out of range; the app then puts it back.
  A country you picked in Settings yourself goes before one the system has. Channels your country does not allow are
  left out of the count.

The built-in adapter takes part as well and keeps its internet connection: while connected it scans less, so
the connection keeps working, and least while you stand still and another adapter is free. An adapter that loses its
connection gets 20 seconds to find it again.

## Monitor mode

**Deep scan** puts an adapter in monitor mode: it stops scanning and listens to everything on its channels, which is
how deauth floods and the probes of Flock cameras are heard. It goes through every channel the adapter may use, 2.4,
5 and 6 GHz, with extra time on 1, 6 and 11.

**Monitor adapter** in Settings decides which one:

- **Auto** takes one adapter in three. With two USB adapters that both have 6 GHz, one of them listens and the other
  scans. When two or more have 6 GHz, Auto takes one of those. Otherwise all adapters scan, which finds more networks.
- **An adapter you pick** always goes in monitor mode during a drive, even when it is your only one with 6 GHz or
  your only adapter. It still finds networks, but a listening adapter hears fewer than one that scans. It must be a
  USB adapter that supports monitor mode and is not connected to a network.

**Every adapter scans** in Settings turns listening off altogether.

## What you see

While a drive runs, the Wardrive page shows a lane for each band with a bar for every channel. See
[the channel analyzer](Wardrive.md#the-channel-analyzer). Hover over the radio line on the map for each adapter's share and
how soon each band's channels come round.

## Measured

These numbers come from simulated radios, not from a drive. A real Linux kernel with simulated tri-band adapters was
driven past 603 access points for 40 seconds with 0.2.78, each in range for about 12 seconds. The share of them that
was heard:

| | 2.4 GHz | 5 GHz | 6 GHz | All |
| --- | --- | --- | --- | --- |
| 1 adapter, 0.2.77 | 38% | 27% | 14% | 30% |
| 1 adapter, hopping five channels a second | 49% | 34% | 24% | 38% |
| 1 adapter, 0.2.78 | 94% | 80% | 54% | 82% |
| 2 adapters, 0.2.77 | 41% | 34% | 15% | 34% |
| 2 adapters, hopping five channels a second | 75% | 66% | 47% | 67% |
| 2 adapters, 0.2.78 | 96% | 87% | 64% | 87% |

Hopping in monitor mode through every channel, 0.2 seconds each, is how passive wardriving tools usually work. Real
adapters, antennas, traffic and speed will give other numbers. `python tools/drive-sim.py` compares more mixes of
adapters with a simpler model.

That model uses the times of a real tri-band USB adapter with the MT7921AU chip: 0.12 seconds to start a scan, then 0.06
seconds a channel. At 30 mph, the share of the access points passed that was heard:

| | 2.4 GHz | 5 GHz | 6 GHz | All |
| --- | --- | --- | --- | --- |
| Desktop, 1 tri-band adapter | 99% | 88% | 63% | 88% |
| CardputerZero, 1 tri-band adapter | 98% | 91% | 34% | 85% |
| CardputerZero, built-in 2.4 GHz and 1 tri-band | 100% | 91% | 34% | 86% |
| Desktop, built-in 2.4/5 GHz and 1 tri-band | 100% | 97% | 79% | 95% |
| Hopping five channels a second, 1 adapter | 45% | 31% | 21% | 35% |

## Limits

- **Windows** has no way for an app to choose Wi-Fi channels: see
  [Microsoft's WlanScan documentation](https://learn.microsoft.com/en-us/windows/win32/api/wlanapi/nf-wlanapi-wlanscan).
  Every adapter scans on its own and two can be on one channel. Desktop reads what an adapter has found every second
  and lets a sweep run to its end before asking for the next, so the 6 GHz part at the end is not cut short.
- **Other programs** on the computer, such as NetworkManager, scan too. Desktop uses what such a scan finds.
- **ESP32 nodes** scan independently.
- **Recon** shares the channels the same way, but keeps its own listening adapters.

With **Direct scans** and **Deep scan** both off, the older way is used: NetworkManager and the helper give each USB
adapter a fixed part of the channels, with short overlaps when one is plugged in or out. **Adaptive wardriving**
belongs to that way; see [Settings](Settings.md).

## Testing

`python tools/scan-soak.py --minutes 60 --report scan-soak.json` runs the older fixed-share path with eight simulated
adapters, failures, hotplug and repeated start and stop, and records memory, threads and CPU time. The **Scan
stability** workflow's `overnight` profile runs it for two four-hour segments. Simulated radios do not replace a
drive with physical adapters.
