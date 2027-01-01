# Aircraft

![Aircraft](screenshots/aircraft.png)

Aircraft is the first tab of the **RTL-SDR** page, which holds everything an RTL-SDR stick does: see
[RTL-SDR](RTL-SDR.md) for the other tabs (Radio, Spectrum, Sensors and Stick).

Linux users can also select experimental [HackRF / PortaPack HRF reception](HackRF.md) on the Stick tab.
The default remains RTL-SDR or an existing system feed; the stick-sharing rules below describe that default.

Plug in an RTL-SDR stick with a 1090 MHz antenna and press **Listen**. Every plane that sends ADS-B appears on the
map as a plane shape pointing where it flies, coloured by what it is, with its callsign, altitude and trail. The map
shows all of them at once, with rings around you for the distance. Emergency squawks (7500, 7600, 7700) are red.

The cards along the top give the sky at a glance: how many aircraft, the nearest one and which way to look, the
highest, the furthest heard since you started, how many are military, and how many messages a second come in. A small
screen shows fewer of them, or none, and leaves the room to the map.

Opening the tab with an RTL-SDR stick plugged in starts listening by itself; **Stop listening** stops it until you
press **Listen** again. Aircraft are heard with the first stick. If Radio, Spectrum or Sensors is using it, the tab
waits and does not take it; pressing **Listen** takes it, and what was using it stops. See
[one stick does one thing at a time](RTL-SDR.md#one-stick-does-one-thing-at-a-time).

The gain the stick listens for aircraft with, its frequency correction and the bias tee are set on the
[Stick](RTL-SDR.md#stick) tab. Aircraft are heard at the most gain unless you pick another there.

When a wardrive takes the stick, the tab shows the wardrive's planes, and when the drive ends it listens on its own
again, unless you pressed **Stop listening** in between.

### Detected

The **Detected** list has two lines for each plane: its callsign with its distance and an arrow pointing to where it is
from you, then its type and operator with its altitude and speed. Choose the order at the top of the list: nearest,
highest, fastest, newest or by callsign. An emergency always comes first.

The buttons above the list count each kind of aircraft around and are the key to the colours. Tap one to see only that
kind, in the list and on the map; tap it again for every aircraft.

The **⋯** button turns the distance rings, the stick's reach and the colours by altitude on or off, and gets the
[aircraft list](#exact-aircraft-types).

### Following a plane

Tap a flight in the list, or a plane on the map, to follow it. The map zooms in to it and keeps it in the middle as
it flies, with a card beside it giving its altitude, speed and distance. A small radar in the corner of the map keeps
the overview: every plane around you, and a frame for the part the map shows. Tap it to see all of them again. The
plane's details take the place of the list. Drag or zoom the map to look around: 15 seconds after your last touch it goes back to the plane. Following ends by itself when the plane is no
longer heard (out of range, or landed), with a note saying so, or when you press
**‹ All planes**; the map then shows every plane again.

The details open with its altitude, speed, distance and heading, then give everything the plane says, in groups:

- **Who**: callsign, ICAO address, registration, country of registration, military or state (and how that is known),
  exact type and type code, the class it sends (Airliner, Helicopter, Drone...), operator, owner and year built.
- **Flying**: barometric and GPS altitude, ground speed, indicated and true airspeed (with km/h or mph), track,
  magnetic heading, climb or descent rate, and the squawk with what it means (7700 emergency, 1200 VFR...).
- **Where**: its position, distance and bearing from you, how high above the horizon it is, and when its position was
  last heard.
- **Flight**: where the flight comes from and goes, any stop on the way, and the airline (looked up online).
- **Heard**: signal strength, how many messages, first and last heard.

With **Look up routes and photos online** on (the [Stick](RTL-SDR.md#aircraft-settings) tab), the plane you tap is
looked up once: its route from adsbdb.com, and a photo of the aircraft from planespotters.net, with the
photographer's name and a link to the photo's page. Only the plane's address and callsign are sent, never where you
are. What was found is kept on this computer, so a plane seen before shows its route and photo with no signal. The
aircraft list's own type and registration always come first; online answers only fill what it lacks.

### Saved for WDGWars and Wardrift

Every plane the tab hears is saved, with a wardrive or without one. A wardrive logs the planes with its other logs.
Without one, the tab keeps them itself, the same way: one record for each aircraft with its callsign, squawk, class,
signal, and its closest and furthest position from you. When you press **Stop listening**, when a wardrive starts,
and every hour while you listen, they are saved in the logs folder as a `.aircraft.json.gz` file, the format
WDGWars and Wardrift take, and **Uploads** sends it to both like a wardrive's (WiGLE takes no aircraft). The line
under the list says how many aircraft are being kept and how many files were saved. A crash or a power cut loses
nothing: what was heard is on disk every 30 seconds and is finished the next time. It needs the time from the GPS or
a set clock, as every log does. Turn it off on the [Stick](RTL-SDR.md#aircraft-settings) tab.

### The map and the radar

The buttons over the map choose what you see:

- **Map** or **Radar**. Radar draws the same planes on a round scope with you in the middle and north at the top, with
  no map behind them. Tap a plane on it to follow it.
- **3D** lays the map flat and stands every plane over it as high as it flies: see [below](#3d-how-high-they-fly).
- **All planes** fits every plane in view. **Near me** shows the sky close around you.
- **⤢** gives the map the whole page, and **+** and **−** zoom.
- **⤓** [saves this map](Offline-maps.md#save-the-map-you-are-looking-at) for when there is no internet.

The thin rings are the distance from you, in miles or kilometres as set in Settings.

Planes glide along their track at their speed between positions, ten times a second, so they move like planes
instead of jumping. With a small antenna a plane can be heard for a minute or more without a position: it flies on at
the speed and heading it last gave, for up to two minutes, and is drawn fainter after 15 seconds because its place is
then an estimate. When a new position puts it elsewhere, it slides there. The same happens on the Wardrive map.

The blue outline is **how far the stick hears**: the furthest plane in each direction since you started listening. It
appears once planes were heard on enough sides of you, and the **Furthest** card gives the distance. A dent in it shows the antenna's blind side or a hill in
the way. Turn it off with the list's **⋯** button or on the [Stick](RTL-SDR.md#aircraft-settings) tab.

With a GPS fix you are in the middle of the map, and it moves with you as you drive, zoomed so that every plane is in
view. With no fix it is centred on the planes. Drag, pinch or zoom it and it
stays where you put it; 15 seconds after your last touch it shows every plane again. A plane beyond the edge of the
map is marked at the edge, pointing the way it flies, with its name, so none is out of sight. A plane you follow
that is no longer heard lets go of the map by itself.

### 3D: how high they fly

**3D** shows the map from the side, like a table, with each plane over the place it is above:

- The line under a plane drops to the ground, where its shadow is. The longer the line, the higher the plane.
- The ribbon behind it is the way it came, climbing and falling as it did.
- The dashed curves behind the map mark 10,000, 20,000, 30,000 and 40,000 feet.
- **Heights ×12** in the corner says how much taller the heights are drawn than the distances. Planes 100 miles away
  fly only 7 miles high, so at true scale they would all look flat on the map.

Drag to turn and tilt it, and double-click an empty spot to put it straight again. The wheel, two fingers or **+** and
**−** change how far it reaches. Tap a plane to follow it. A plane that has not sent its height is drawn on the
ground. It uses the same map as the flat view, saved maps too, and needs no graphics card.

### Listed but not on the map

A plane is drawn once its position is known, and it sends that in two halves. With a GPS fix of your own, one half is
enough for a plane within 150 km, where it can only be in one place; further out, or with no GPS fix, both halves have
to be heard within ten seconds of each other. Either way a second message has to agree before the plane is drawn. A
plane on the ground is drawn once both of its halves give the same place.

The line under the map counts the rest as "with no position yet". Many military and older aircraft never send a
position: they are listed with their altitude and speed, and never reach the map.

While no plane is on the map, a line at its foot says why: none heard yet, planes heard that have not sent a position
yet, planes hidden by the kind picked above the list, or, after 20 seconds with not a single aircraft message, a reminder to check
the antenna (screwed on, upright, with a view of the sky) and the gain.

### What hears the planes

The line under the map says what listens and how much it hears: "Listening with dump1090-mutability · 40
messages a second". dump1090 is used when it is installed (the installer adds it): it hears far more planes than
`rtl_adsb`, and mends a message with one damaged bit instead of dropping it. `rtl_adsb` is used without it, or when
the bias tee is on (dump1090 cannot switch it), or when picked under **Decoder for aircraft** on the
[Stick](RTL-SDR.md#stick) tab. Messages a second tell an empty sky from a stick that hears nothing: near a city a
stick indoors hears tens a second, a good antenna outdoors hundreds. At 0, check the antenna, and run the Stick tab's
**Check**.

The decoder runs at full speed on any core, so a busy laptop (a wardrive's map, Deep scan) never makes it lose
messages.

### Plane colours

Each plane is drawn in the colour of what it is, as the plane itself says (its emitter category) or the aircraft list
knows it. The buttons above the list are the key.

| Colour | What it is |
| --- | --- |
| Blue | Airliner or heavy jet, or a flight with an airline's callsign |
| Violet | Business jet or small aircraft |
| Yellow | Light aircraft (a Cessna 172, an ultralight) |
| Orange | Helicopter |
| Pink | Glider, balloon, skydiver or drone |
| Cyan | Type not sent |
| Green ★ | Military or other state aircraft |
| Red | Emergency squawk (7500, 7600, 7700) |

The Wardrive map uses the same colours. To colour planes by how high they fly instead, turn on **Colour planes by
altitude** with the list's **⋯** button or on the [Stick](RTL-SDR.md#aircraft-settings) tab: military stays green and emergencies red.

### Military aircraft

Military and other state aircraft are drawn in green with a **★** star, on this map and on the
Wardrive map, and their row starts with ★. The **Military** card says how many are around, and the **Military** and
**Civil** buttons above the list show only those. A plane counts as military when:

- its **callsign** is one only state aircraft use: RCH (Reach), CNV (Convoy), PAT, SAM, SPAR, PEDRO, EVAC, TEAL,
  RRR (Royal Air Force), GAF, CTM, CFC and other air forces' designators, always followed by a flight number;
- its **ICAO address** is in a block a state keeps for its military: the US block above the last civil N-number, and
  the UK, French, German, Italian, Canadian, Australian and other military blocks;
- its **type** is military only (C-17, KC-135, C-130, F-16, Black Hawk, V-22, Eurofighter...);
- or the aircraft list marks it military.

The details say which of these it was, so you can judge it. Not every military aircraft sends ADS-B, and some send it
with a civil-looking address.

### Exact aircraft types

ADS-B only sends a rough class. The exact type, registration, owner and year come from a free list of registered
aircraft (about 10 MB, the free tar1090 list). It is fetched by itself the first time planes are heard without it
(at most once a day if that fails), or press **Get aircraft types**. After that it works with no signal.
You can also put your own list in `~/.local/share/quartermaster-desktop/` as `aircraft.csv.gz` (tar1090 format) or
`aircraft.csv` (the OpenSky Network aircraft database) and restart. Without a list, the airline (from the callsign),
the class, the country and US registrations (worked out from the address) are still shown.

While you wardrive, the planes also fly across the Wardrive map, each labelled with its callsign, airline, altitude,
speed and kind, with a bar of how many are around now and how many the drive has logged. See
[Wardrive](Wardrive.md#everything-else-you-plug-in). Pressing **Stop listening** here during a drive takes them off
the Wardrive map until the next drive; the drive still logs them.

When a wardrive is running and the ADS-B setting is on, Aircraft shares the wardrive's receiver, as on the
CardputerZero. The wardrive keeps that stick until it ends, so Radio, Spectrum and Sensors need a second stick while
you drive.
