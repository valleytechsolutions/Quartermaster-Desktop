# How the Wi-Fi channels are shared

On Linux every Wi-Fi adapter in a wardrive draws from one pool of channels. When an adapter is free it takes a
slice, a few channels and under a second of scanning, made of the channels that have waited longest and that no
other adapter is on. So no two adapters that share the pool visit the same channel at once, and plugging an adapter
in or out changes only how soon every channel comes round again.

Turn on **Direct scans** in Settings (on in **Maximum coverage**, and switched on for installs that used the older
Shared USB coverage). It needs the radio helper that `install.sh` and the app's **Update** button put in
place. An older helper still works for USB adapters, but leaves a built-in one on its own.

## What decides where an adapter goes

- **Busy channels come round more often.** How often follows from how long a visit takes and how many new networks
  turn up there. It starts from where access points usually are and is learned during the drive.
- **No channel is forgotten.** Every channel your adapters may use is visited at least about every 45 seconds,
  however quiet it is.
- **6 GHz on tri-band adapters.** 6 GHz channels are in the same pool. When a 2.4 or 5 GHz access point names its
  6 GHz channel, that channel is moved forward.
- **A channel that cannot be used stands alone.** If the driver refuses a slice, it is halved until the one refused
  channel is found. The others carry on, and that one is tried again from time to time.
- **The country.** With no country set, Linux switches 6 GHz and other channels off. The app hands your country from
  Settings to Linux when it finds it in that state, also after an adapter is plugged in again. Channels your country
  does not allow are left out of the count.

The built-in adapter takes part as well and keeps its internet connection: while connected it scans a little less, so
the connection keeps working.

**Deep scan** listens with one adapter in three when there are three or more. With one or two, all of them scan,
which finds more networks. **Every adapter scans** in Settings turns listening off altogether.

## What you see

While a drive runs, the Wardrive page shows a lane for each band with a bar for every channel. See
[the channel lanes](Wardrive.md#the-channel-lanes). Hover over the radio line on the map for each adapter's share and
how soon each band's channels come round.

## Measured

These numbers come from simulated radios, not from a drive. A real Linux kernel with simulated tri-band adapters was
driven past 603 access points for 40 seconds, each in range for about 12 seconds. The share of them that was heard:

| | 2.4 GHz | 5 GHz | 6 GHz | All |
| --- | --- | --- | --- | --- |
| 1 adapter, 0.2.77 | 38% | 27% | 14% | 30% |
| 1 adapter, hopping five channels a second | 49% | 34% | 24% | 38% |
| 1 adapter, now | 94% | 80% | 54% | 82% |
| 2 adapters, 0.2.77 | 41% | 34% | 15% | 34% |
| 2 adapters, hopping five channels a second | 75% | 66% | 47% | 67% |
| 2 adapters, now | 96% | 87% | 64% | 87% |

Hopping in monitor mode through every channel, 0.2 seconds each, is how passive wardriving tools usually work. Real
adapters, antennas, traffic and speed will give other numbers. `python tools/drive-sim.py` compares more mixes of
adapters with a simpler model.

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
