# Plan a drive

![Plan a drive](screenshots/plan.png)

Optional: nothing changes unless you turn a plan on.

1. Open **Plan**. Click the map along the streets you want to cover. **Undo** takes back the last stop.
2. Name it and press **Save**. Plans are saved as GeoJSON in `~/quartermaster/plans`, which other map apps open too.
3. Press **Use on Wardrive**. The plan shows on the Wardrive map as a dashed purple line, and the **Plan** button
   there shows how much of it you have driven, such as **Plan 64%**. The button turns the plan on and off.

**Export GPX** saves the plan as a GPX route for a phone or car navigator.

## WDGWars on the map

Press **Wars** at the top of the Plan map (or on the Wardrive map) to plan through WDGWars territory:

- **Territory tiles** near the middle of the map, shaded in each team's colour. Your own team is in the accent
  colour; a tile is fainter the more it has worn off.
- **White Rabbit targets** as white rings, named when you zoom in.
- Your **team and rank**, and how many targets and tiles are shown, in a line under the button.

It uses your WDGWars API key (Settings > API Keys) and asks WDGWars in the background at most once a minute, with the
place rounded to about a kilometre. The last answer is kept in `~/quartermaster/wdgwars`, so the layer shows at once
when the app starts, even with no internet. The button is the same on both maps: turning it on or off on one turns
it on or off on the other.
