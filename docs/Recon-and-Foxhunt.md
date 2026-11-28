# Recon and Foxhunt

## Recon

![Recon](screenshots/recon.png)

Recon listens for the devices around you and flags the ones Quartermaster has detections for: Flock and other
licence plate cameras, body cameras, trackers such as AirTags and Tiles, and devices that seem to follow you from
place to place. Alerts use the same tones as Quartermaster.

The **radar** turns with you while you move, so ahead is up. Standing still, it shows north up and says so, because a
GPS cannot tell which way you face when you are not moving. You are in the middle:

- A **filled dot** is a device whose place was worked out from readings taken as you moved, with a faint circle for
  how sure it is. Its distance and direction are the best fit of all the readings.
- **Two hollow marks joined by a dashed line** are a device you passed in a straight line. It is on one side of your
  path or the other, and the signal alone cannot say which. Turn a corner and it becomes a filled dot.
- A **hollow mark** is a device known only by its signal: its distance is right, but its angle on the radar only keeps
  it apart from the others. Flagged ones also get a dotted ring at that distance.
- Orange is flagged, red is a strong signature or something following you, blue is Wi-Fi, purple is Bluetooth.
- The range sets itself from 25 m to 400 m so every flagged device fits.

Beside the radar, every **flagged device** has a signal bar. It climbs to the right as you get closer and falls back to
the left as you move away, gliding between readings, with the signal in dBm and the distance it suggests.

Click a device on the radar to hunt it with Foxhunt.

### How sure the places are

One Wi-Fi or Bluetooth antenna cannot tell direction. What it can do is hear the same device from many places as you
move. Every place around you is tried: for each, the app works out the device's own transmit power that best explains
the readings (devices differ a lot, so it is never assumed) and scores how well the signal then fades with distance.
Each reading is placed where you were at the moment it was heard, not where you are now.

The circle is drawn to hold the device about nine times in ten. A place is only shown as found when that circle is
under 60 m. In tests driving round a block past devices at random spots, found places were within 11 m nine times in
ten, and the circle held the device every time. Readings that are all faint (far away, through buildings) make a large
circle rather than a confident wrong answer.

## Foxhunt

![Foxhunt](screenshots/foxhunt.png)

Pick a device on the left (or click one on the Recon radar) and press **Hunt this one**.

- The big number is the signal now. **Warmer** and **Colder** tell you whether it is rising or falling.
- The clicks come faster and higher as you get closer, like a Geiger counter. **Sound on** turns them off.
  They need `alsa-utils`, which the installer adds.
- The map shows every reading as a dot coloured by strength, the likely place with a circle for how sure it is, and
  its distance and direction from you, such as "About 40 m NE (± 12 m)". After a straight pass it shows both possible
  places and says "About 30 m NE, or 32 m SE": turn off your line to tell which.
- The graph shows the last minute and a half of signal.

Foxhunt only listens. It never connects to or sends anything to the device.
