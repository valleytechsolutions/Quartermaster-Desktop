# Plan a drive

![Plan a drive](screenshots/plan.png)

Plan the streets you mean to cover, then drive them with turn-by-turn directions, the way a phone gives them.
Optional: nothing changes unless you start a plan.

Streets and their names come from your [offline maps](Offline-maps.md), so planning and directions work with no
signal. Where no map file covers the place, stops join in straight lines and the directions say "turn left" without a
street name. The Plan page tells you when that happens.

## Stops

1. Open **Plan**. Tap the map where the drive starts, then each place you want to pass. The drive follows the streets
   between them, and the **Directions** list shows every turn with its street and distance.
2. Drag a stop to move it. Right-click a stop to take it away. Tap the purple line to add a stop in between.
   **Undo**, **Reverse** and **Clear** do what they say. **Round trip** brings you back to the start.
3. Tap a direction to see that turn on the map.
4. Name it and press **Drive it**.

## Cover an area

![Cover an area](screenshots/plan-area.png)

Pick **Cover an area**, tap the middle of the neighbourhood and pick its size. **Plan every street** plans one drive
down every street inside the circle, starting from where you are and ending back there. It keeps going straight where
it can and takes the shortest way between streets.

## Drive it

![Turn-by-turn on the Wardrive map](screenshots/guidance.png)

**Drive it** saves the plan, opens the Wardrive map and starts the directions:

- The banner shows the next turn as a road-sign arrow, how far it is, the street, and the turn after it.
- On the right: what is left, the time it takes, when you arrive and how much of the plan is done.
- The plan ahead is bright purple and what you have driven is dimmed. A gold ring marks the next turn.
- The map takes the whole page (**Big map**, or F9 to switch it yourself) and keeps your position low, so you see the
  road ahead.
- **Voice** speaks the directions: once well before a turn ("In 900 feet, turn left onto Main Street") and again as you
  reach it. It uses Speech Dispatcher or eSpeak NG, which Parrot and Kali already have. Elsewhere,
  `sudo apt install speech-dispatcher` (or `espeak-ng`).
- Leave the plan and the banner turns amber and says where the line is ("320 ft to your left"). With an offline map,
  the app finds the way back along the streets and rejoins the plan just ahead of where you left it.
- At the end the banner says **Plan complete**. **End** stops the directions.

Guidance does not start the wardrive: press **Start wardrive** when you are ready, or turn on Auto start in Settings.
Close the app in the middle of a drive and the directions pick up where you were when it opens again.

On the Wardrive page, **Plan** shows a saved plan and how much of it you have covered, such as **Plan 64%**, and
**Guide me** starts its directions.

## Files

Plans are saved as GeoJSON in `~/quartermaster/plans`, which other map apps open too. The **Saved** tab opens,
shows, exports and deletes them.

- **Export GPX** saves the drive as a GPX track, with every turn and its direction as a route, for a phone or a car
  navigator.
- **Import GPX/KML** opens a route from another app. A route or waypoints become stops planned along the streets; a
  recorded track is driven as it is.

Distances are in miles and feet or kilometres and metres, from your computer's language settings.
