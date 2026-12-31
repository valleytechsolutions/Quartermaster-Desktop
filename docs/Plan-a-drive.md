# Plan a drive

![Plan a drive](media/plan-tour.png)

The Plan page is made for taking ground on WDGWars: pick the squares you want, and the app plans **one drive down
their streets** (as much of each square as you choose), or drop pins on the places you want to go and it plans the
way there, sweeping the squares on the way if you like. Then it gives you spoken turn-by-turn directions while you
wardrive it.

The buttons over the map choose what a tap does: **Squares**, **Territory**, **Route** (destinations), **Start**
and **End** pins. The top of the panel holds the one choice that matters for that mode, and once a drive is planned
each choice shows how long it would take, so you can pick by the time you have. Changing it is instant.

**Drag a pin** to move it, or tap it again in its own mode to take it out. **Start drive** stays at the bottom of the
panel, however far the panel is scrolled.

## Library, Editor and Review

The panel sits beside the map on a wide screen and below it on a narrow screen. Use the minus button to
expand the map and **Show panel** to bring it back.

- **Library** finds and organizes saved plans. Tap a plan to open its preview. The library stays visible so
  you can mark a favorite, organize the plan or select another one.
- **Editor** holds the plan name, settings, notes and turns. Choose a stop under **Stop details** to give
  it a name and a note. Trip notes and stop notes are included in the saved GeoJSON and printed itinerary.
- **Review** shows distance, estimated time, stops and the last update. Choose another saved plan to compare
  the two versions. Different values are highlighted and the panel reports changed stops, including changes
  to their names or notes. **Open saved version** switches plans. **Fit whole route** recenters the preview.

### Edits and recovery

**Undo** and **Redo** keep up to 50 editing steps during the session, including **Clear**. Edits made together
in a text field count as one step. Opening another saved plan starts a fresh history.

After a short pause in editing, the app writes the current inputs to `~/quartermaster/plans/.draft.json`.
Leaving the page and closing the window also save pending changes. On the next visit, choose **Restore draft**
or **Discard**. An earlier draft stays protected until you make that choice. The draft includes the inputs
for the current plan and any notes. Keep the original file for drafts based on a saved plan. Saving the plan
clears its draft. Draft recovery does not start a drive.

### Offline checks and print

**Review** checks installed MBTiles and PMTiles files at up to 128 positions along the stored line, including
its ends. Each check looks for a tile at zoom 14 or the file's highest zoom if lower. The check runs locally.
There may still be gaps between samples or at other zoom levels. Press **Check again** after adding maps.

**Preview itinerary** shows the document before export. **Save PDF** writes a printable A4 document with a
route sketch, the trip summary, your stop names and notes, and the existing turn list. Review the notes before
sharing a file.

## Take whole squares

1. Open **Plan**. The map shows the WDGWars square grid (0.02°, about 2 km across). Press **Wars** to see who holds
   each square.
2. With **Squares** chosen at the top of the map, **tap one or more squares**. Tap a square again to take it out.
   A moment after the last tap the drive is planned and drawn, with arrows the way you drive it when you zoom in.
3. Optional: press **Start** and tap where you will set off (else the drive starts from where you are), then tap
   **End** and where it should end. Under the drive, choose to finish back at the start, at the end pin (the map
   then asks you to tap one), or anywhere (the shortest).
4. Under **How much of each square**, choose:
   - **Quick**: a fast pass. Only enough streets that no street of the square is more than about 250 m from the
     drive: long runs side by side, linked up into a sweep.
   - **Thorough**: skips dead ends and side streets within about 100 m of a street driven.
   - **Complete** (the default): every street of every block, the whole square.
5. Press **▶ Start drive**. The plan is saved, the wardrive starts and the Wardrive map gives the directions.

With Quick or Thorough the panel says how much of the squares' street the drive takes (for example "38% of the
52 km of street there, none of it more than about 250 m from the drive"). Streets are kept or left whole, so the
drive is a few long passes, not a scatter of blocks. **Plan the rest** of a Quick or Thorough plan drives every
street it left.

The panel says how long the drive is, about how long it takes at a wardriving pace, how many streets it covers, and
how much of the driving goes over a street a second time to link the streets up.

These distances describe the route geometry, not measured Wi-Fi range or guaranteed discovery. Reception varies
with antennas, terrain, buildings, speed and channel timing. Review every route against current signs and road conditions.

### How the drive is planned

Coverage planning uses a route-inspection approach: the selected streets become a graph of junctions, connecting
paths link the covered areas, and repeated segments produce a continuous tour. Streets driven twice are paired so that
the extra distance is short, and the order at each junction is chosen to go straight on where it can and to turn
round only where little else works. This is a very good drive, not a proof of the shortest one.

One-way streets are driven their own way. A street that cannot be driven both to and away from by the map's one-way
directions is left out, and the panel says how many there are; the rest of the plan goes ahead. When streets are out
of reach like that, the planner also looks for a way about 1.6 km outside the squares.

Motorways can connect areas but are not swept. The planner does not have live closures, traffic or every turn
restriction. Review the result before travelling. Up to 25 squares fit in one area plan.

The streets come from your offline maps (Settings > Offline maps), so a plan works with no signal. Where there is no
offline map and the online map is allowed, the streets are read from the online map and kept on disk, so a plan made
at home drives fine on the road.

## Take a whole territory

Press **Territory** at the top of the map and tap a square a rival team holds: every square of that team's ground
joined to it is picked at once, nearest first, up to 25. Tap a picked square again in Territory mode to take that
whole group out, or press **Undo**. The Wars layer turns on by itself; it needs your WDGWars API key in
Settings > API Keys.

Each picked square is labelled with who holds it and how many networks it has, and once planned, how much street is
in it and about how long it takes. The **Turns** list in the panel shows every turn of the drive; tap one to see it
on the map.

## Keep going where you left off

What you have driven of a plan is kept, even after the app closes, and the plans list shows how much of each is
done. Open a plan that is part driven and press **Plan the rest** to plan a new drive over only the streets left,
from where you are. When you reach the end of a plan with streets missed, the directions offer **Drive the missed**
to go back for them.

## Sweep between two pins

With no squares picked, set a **Start** and an **End** pin: the drive goes down every street within the **sweep**
either side of the line between them (narrow 200 m, medium 400 m or wide 800 m), from the start to the end.

## Drive to destinations (Route)

Choose **Route** and tap the map to drop destination pins, as many as you like: they are numbered in the order you
drop them, and the drive goes to each in turn. Tap a destination again to take it out, or press **Undo**. The drive
starts where you are (or at the **Start** pin, if you set one); with no GPS fix and no Start pin, the first
destination is where it starts. An **End** pin is the last destination.

**Shortest order** puts the destinations in the order that makes the shortest drive. The start stays first and an
**End** pin stays last, and the names and notes you gave the stops go with them. **Undo** puts your order back.

Under **How to get there**, choose:

- **Direct**: a street route to each destination, without coverage sweeps. It uses distance and road-class weights,
  not live traffic or a fastest-travel-time service.
- **Detour**: still heads to each destination, but on the way it sweeps every WDGWars square the direct route runs
  through: a Quick sweep of each (no street of the square more than about 250 m from the drive).
- **Max**: every street of every block of each square on the way, as Complete does.

A square the direct route only clips a corner of (less than 150 m through it) is not swept, and a square swept on
the way to one destination is not swept again on the way to the next. The times on Detour and Max are worked out
ahead for trips through up to 12 squares; on longer ones, press the choice to plan it. The squares are swept a few at a time, each
sweep ending on the side of the next destination, so the drive keeps moving the right way. Squares swept show on
the map, with the street in each, and fill in on the Wardrive map as you drive them. One trip sweeps up to 60
squares: for a longer journey, create separate plans or use Direct. On a long trip the streets along the way are
read, not the whole region between. Straight lines are drawn where there is no street map.

## Driving it

The Wardrive map shows the next turn in a banner over the map: the turn arrow, how far, the street, the turn after
it, what is left and when you arrive. Directions are spoken through Speech Dispatcher or eSpeak (**Voice** turns
them off; install `speech-dispatcher` or `espeak-ng` if the button is greyed out). If you leave the plan, the way
back along the streets is found; a missed street is not skipped over to a later part of the plan.

The part of the plan you have driven is dimmed, the way ahead is bright, and each square fills in with the share of
its streets driven, such as **64%**, turning green when it is done. The **Plan** button shows the share of the whole
plan. **End** stops the directions; **▶ Guide me** on the map starts them again. If the app is closed in the middle
of a plan, the directions come back when it starts.

## Your plans

Plans are saved as GeoJSON in `~/quartermaster/plans` with their squares, pins and turns. Other map apps can
open these files too.

- Use **Favorite** for quick access. **Organize** changes the displayed name and assigns a folder.
  Folders and names are kept in `.library.json`. The plan file and its progress stay in place, so existing
  references still work. The **All plans** menu also lists favorites, unfiled plans and your folders.
- Type part of a name in **Find a saved plan**. The count shows how many plans match.
  Sort by **Recent**,
  **Name**, **Longest** or **Shortest**. Plans whose lengths are still loading appear last when sorting by length.
- Tap a plan to open it. The overview fits the route again when you rotate or resize the window. If you pan
  or zoom in on a detail, the map keeps your view.
- **Save copy** opens a separate plan with its own progress. The original plan and its progress stay intact.
  If a copy already exists, the next copy gets a number. Deleting a plan asks for confirmation and removes
  that plan's saved progress as well.
- **Show on Wardrive** shows the plan on the Wardrive map without directions. **GPX** saves the drive with
  turn directions and your pins as waypoints for a phone or car navigator.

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
