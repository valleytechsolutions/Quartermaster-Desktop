# Recon and Foxhunt

## Recon

![Recon](screenshots/recon.png)

Recon listens for the devices around you and flags the ones Quartermaster has detections for: Flock and other
licence plate cameras, body cameras, trackers such as AirTags and Tiles, and devices that seem to follow you from
place to place. Alerts use the same tones as Quartermaster.

The **radar** is drawn heading-up, with you in the middle:

- A **filled dot** is a device whose place was worked out from readings taken as you moved: its distance and direction
  are the best fit of all of them.
- A **ring** is a device heard from one spot only: its distance comes from the signal strength, and it is put on the
  ring at that distance until you move.
- Orange is flagged, red is a strong signature or something following you, blue is Wi-Fi, purple is Bluetooth.
- The range sets itself from 25 m to 400 m so the nearest devices stay readable.

Click a device on the radar to hunt it with Foxhunt.

### How sure the places are

One Wi-Fi or Bluetooth antenna cannot tell direction. What it can do is hear the same device from many places as you
move. Each reading gives a rough distance, and the place that fits all of them best is the estimate. The more you move
around a device, and the more different directions you hear it from, the smaller the circle gets. Driving past in a
straight line leaves it unsure which side of the road the device is on, and the circle says so.

## Foxhunt

![Foxhunt](screenshots/foxhunt.png)

Pick a device on the left (or click one on the Recon radar) and press **Hunt this one**.

- The big number is the signal now. **Warmer** and **Colder** tell you whether it is rising or falling.
- The clicks come faster and higher as you get closer, like a Geiger counter. **Sound on** turns them off.
  They need `alsa-utils`, which the installer adds.
- The map shows every reading as a dot coloured by strength, the likely place with a circle for how sure it is, and
  its distance and direction from you, such as "About 40 m NE (± 12 m)".
- The graph shows the last minute and a half of signal.

Foxhunt only listens. It never connects to or sends anything to the device.
