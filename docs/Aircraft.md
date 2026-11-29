# Aircraft

![Aircraft](screenshots/aircraft.png)

Plug in an RTL-SDR stick with a 1090 MHz antenna and press **Listen**. Every plane that sends ADS-B appears on the
map as a plane shape pointing where it flies, coloured by altitude, with its trail. The list beside it gives the
flight, altitude, speed, distance from you, heading and squawk. Emergency squawks (7500, 7600, 7700) are red.

Opening the page with an RTL-SDR stick plugged in starts listening by itself; **Stop listening** stops it until you
press **Listen** again.

The list gives each plane's flight, exact type, operator, altitude, speed, distance, heading, squawk and
registration. Click a flight to follow it: the map centres on it and the note below says everything known of it:
callsign and airline (or air force), type (Boeing 787-9 Dreamliner, B789) and the class it sends (Airliner,
Helicopter, Drone...), year built, registration, ICAO address, country of registration, altitude, speed, heading,
climbing or descending, distance, squawk, signal and how many messages were heard.

### Exact aircraft types

ADS-B only sends a rough class. The exact type, registration, owner and year come from a free list of registered
aircraft: press **Get aircraft types** once (about 10 MB, the free tar1090 list). After that it works with no signal.
You can also put your own list in `~/.local/share/quartermaster-desktop/` as `aircraft.csv.gz` (tar1090 format) or
`aircraft.csv` (the OpenSky Network aircraft database) and restart. Without a list, the airline (from the callsign),
the class, the country and US registrations (worked out from the address) are still shown.

While you wardrive, the planes also fly across the Wardrive map, each labelled with its callsign, airline, altitude,
speed and kind, with a bar of how many are around now and how many the drive has logged. See
[Wardrive](Wardrive.md#everything-else-you-plug-in). Pressing **Stop listening** here during a drive takes them off
the Wardrive map until the next drive; the drive still logs them.

When a wardrive is running and the ADS-B setting is on, Aircraft shares the wardrive's receiver, as on the
CardputerZero.
