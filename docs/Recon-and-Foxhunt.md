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
- The range sets itself from 25 m to 400 m so every flagged device fits. It zooms out at once and back in only after
  everything has stayed closer for a few seconds, so the scope does not jump. Devices past the range wait in the band
  round the edge. Each ring's distance sits on a small plate, and ticks round the rim mark every 10°.
- Flagged devices **ping** as the sweep passes over them and fade until it comes round again. Their names sit on small
  plates placed where they hide neither you, north nor each other.
- Hover a mark for what it is, its signal, how far it is and how sure that is.

Beside the radar, every **flagged device** has a signal bar. It climbs to the right as you get closer and falls back to
the left as you move away, gliding between readings, with the signal in dBm and the distance it suggests.

Each flagged device also has a small line of its last readings and an arrow beside its signal: up (green) when it is
getting stronger, so you are getting closer, down when it is fading. A line above the list counts what is flagged
right now by kind (Flock 3, Axon 1 and so on).

The switch in the radar's top right corner keeps it to **All**, only the **Flagged** devices, only **Wi-Fi** or only
**BT**, so a busy street does not bury what matters. The choice is remembered.

The list keeps a steady order while you read it: what is still around first, then anything that may be following
you, then the surest finds, then the newest. A device unheard for 15 seconds fades in place and says how long ago it
was heard. Hover a row for everything known about it: why it was flagged, its maker, channel, how often and since when
it has been heard, and its best signal.

Tap a device in the list, or an alert, to ring it on the radar. Click a device on the radar, or double-click it in the
list, to hunt it with Foxhunt. Right-click a row to hunt it, copy its address or name, or open History.

The radar is drawn in layers, so its sweep stays smooth with thousands of devices around: only the flagged devices
are drawn again each frame. On a square screen such as the HackberryPi's, the radar sits beside the lists.

## History

![Recon history](screenshots/recon-history.png)

The **History** tab at the top of Recon sums up every past Recon session and every drive's Drive Alerts, read back
from their logs (`recon/recon_*.jsonl` and `recon/drive_*.jsonl`). Unlike Sightings, a session with no GPS fix still
counts, so Recon run at a desk shows up too.

- **The headline numbers**: sessions, flagged devices, alerts, devices back on more than one session, devices that
  came within a few metres (a best signal of -55 dBm or stronger), and the time logged.
- **What was found**: a ring of every kind. Click a kind to look at it alone; the chip at the top puts every kind back.
- **When they show up**: a week of hours, Monday at the top and midnight on the left, brighter where more devices were
  heard. Hover a square for the count. The busiest hour is named under it.
- **New devices over time**: how many new Wi-Fi and Bluetooth devices each stretch of time brought, with a red mark
  where alerts went off.
- **Devices worth a look**: anything that followed you first, then what keeps coming back. Each row has a small line
  of its signal and its best reading. Pick one to see its **signal over time** across every visit, on bands from far
  (red) to very close (green), with its evidence and when it was first and last heard.
- **How close they came**: the flagged devices by their best signal.

Pick **every log**, only Recon sessions, only drives, or one session from the list at the top. The logs are read in
the background and kept in a small cache, so opening History again only reads what is new. Months of logs are summed
up in the background as well, so picking a kind or a session never freezes the window.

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
