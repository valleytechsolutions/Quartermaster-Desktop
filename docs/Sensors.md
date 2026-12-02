# Sensors

![Sensors](screenshots/sensors.png)

**Sensors** is a tab of the **ADS-B** page. See [ADS-B and the RTL-SDR toolkit](RTL-SDR.md) for the other tabs.

It lists what an RTL-SDR stick hears on the sub-GHz bands through
[rtl_433](https://github.com/merbanan/rtl_433): tyre pressure sensors, weather stations, utility meters, doorbells,
alarm sensors and remotes. It only listens. Each sensor gets one row, with what it last said, how strong it was, how
often it was heard and over how much of your route.

## What you need

- An RTL-SDR stick. Pressing **Listen** here uses a stick that is free, the last one first. With only one stick it
  takes it from the Aircraft, Radio or Spectrum tab, and a note says what stopped.
- Along with a wardrive, sensors take a **second stick**, because the wardrive logs aircraft with the first while
  Aircraft are on or on Auto. With only one stick, turn **Aircraft** off in Settings and sensors use it.
- `rtl_433`. The installer adds it (`sudo apt install rtl-433`; on Fedora, which has no package, build it from https://github.com/merbanan/rtl_433). The page says so when it is missing.

## Listening

- **Listen** starts it at once. **Stop** ends it. While a wardrive is using every stick, Listen says so: the wardrive
  keeps its sticks until it ends.
- With **Settings > Network watch and sensors > Sensors** on **Auto** (the default), it also listens with every
  wardrive whenever a stick is free, and stops with the wardrive.
- **Sensor frequencies** on Auto picks from your country: 315 and 433.92 MHz in the Americas and Japan, 433.92 and
  868 MHz in Europe and most of the world, 433.92 and 915 MHz in Australia and New Zealand. It switches between the
  two every 30 seconds.

Every sensor is written to `~/quartermaster/sensors/sensors_<time>.jsonl` with the place it was heard. **Open folder**
shows them. These logs are kept on your computer: they are not uploaded.

## Car following you?

Every car's tyre sensors send their own fixed number while it drives. A tyre sensor heard again and again along your
route, in at least four places over 2 km apart and for at least 10 minutes without a break of more than 7 minutes, is a car keeping behind you. While you
wardrive, that raises a **Car following you?** Drive Alert, with its tone, once per car: the tyres heard at the same
moments are counted as one car.

Your own car's sensors do the same, so mark them once:

- While driving with Listen on, press **My car**: the four strongest tyre sensors of the last three minutes, the ones
  inside your own car, are marked as yours.
- Or select rows and press **Mine**. Press it again to undo.

Gold rows are yours and never alert. Red rows seemed to follow you.

It is a hint, not proof: a car on the same commute or a long motorway queue can look the same. Look at where and when
on the [Analyze](Analyze.md) map.
