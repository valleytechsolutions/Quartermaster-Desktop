# Aircraft

![Aircraft](screenshots/aircraft.png)

Plug in an RTL-SDR stick with a 1090 MHz antenna and press **Listen**. Every plane that sends ADS-B appears on the
map as a plane shape pointing where it flies, coloured by altitude, with its trail. The list beside it gives the
flight, altitude, speed, distance from you, heading and squawk. Emergency squawks (7500, 7600, 7700) are red.

Click a flight in the list to follow it: the map centres on it and the line below says whether it is climbing,
descending or level.

While you wardrive, the planes also fly across the Wardrive map, each labelled with its callsign, airline, altitude,
speed and kind, with a bar of how many are around now and how many the drive has logged. See
[Wardrive](Wardrive.md#everything-else-you-plug-in). Pressing **Stop listening** here during a drive takes them off
the Wardrive map until the next drive; the drive still logs them.

When a wardrive is running and the ADS-B setting is on, Aircraft shares the wardrive's receiver, as on the
CardputerZero.
