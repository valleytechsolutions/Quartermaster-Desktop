# Plan a drive

![Plan a drive](screenshots/plan.png)

Optional: nothing changes unless you turn a plan on.

1. Open **Plan**. Click the map along the streets you want to cover. **Undo** takes back the last stop.
2. Name it and press **Save**. Plans are saved as GeoJSON in `~/quartermaster/plans`, which other map apps open too.
3. Press **Use on Wardrive**. The plan shows on the Wardrive map as a dashed purple line, and the **Plan** button
   there shows how much of it you have driven, such as **Plan 64%**. The button turns the plan on and off.

**Export GPX** saves the plan as a GPX route for a phone or car navigator.

## WDGWars on the map

Press **Wars** at the top of the Plan map (or on the Wardrive map) to see who holds which ground in WDGWars:

- **Every team's cells** on the map, in each team's own colour from WDGWars, the same grid the WDGWars map draws
  (0.02° cells, about 2 km). Zoomed far out, each team's outline instead. Players with no team show as **Solo players**.
- **The key** in the bottom left corner: which colour is which team and how many cells each holds on screen, your
  own team first with a ★.
- **Tap a cell** on the Wardrive map for who holds it, how many networks and players are in it, and, for your own
  team's cells, how it is holding (Decaying, Critical: half strength, Vulnerable: one rival scan takes it).
- **Your own cells that are wearing off**, edged amber (critical) or red (vulnerable) with a hatch, so ground about to
  be lost stands out.
- **White Rabbit targets** as white rings, named when you zoom in.
- Your **team and rank**, and how many cells, teams and targets are shown, in a line under the button.

With the layer on, the Wardrive page says so when you drive onto another team's ground ("Entering Crusade ground"),
or back onto your own when one of your cells there is about to be lost. Settings > WDGWars ground turns that off.

It uses your WDGWars API key (Settings > API Keys) and asks WDGWars in the background: the territory of what the
map shows (a little more, so a small pan asks nothing), again when you move the map away or every 5 minutes (how
often WDGWars refreshes it), the targets once a minute and your game state every 45 seconds.

**With no internet.** Every area the map has shown is kept in `~/quartermaster/wdgwars/territory.json` (up to 50,000
cells; the oldest go first), so the territory is there with no signal, and the line under the button says how old it
is. Saving an offline map region (Settings > Offline maps) saves that region's territory too. Each time the internet
is back, the area on screen is brought up to date.

The button is the same on both maps: turning it on or off on one turns it on or off on the other.

## Pins

Press **Pin** on the Wardrive map (or **P**) to pin where you are: a network to come back to, an odd signal, a cell
you want to take. Pins show on the Wardrive and Plan maps; tap one for when and where it was dropped and how far it
is, and tap that note to remove it. **Export GPX** on the Plan page puts your pins in the file as waypoints.

## Scale bar

Every map has a scale bar beside the map credit, in miles and feet or kilometres and metres as Settings > Distance
units says.
