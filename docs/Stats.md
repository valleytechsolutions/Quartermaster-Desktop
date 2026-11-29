# Stats

![Stats](screenshots/stats.png)

The Stats page shows your own numbers on **WiGLE**, **WDGWars** and **Wardrift** side by side, and how each one has
grown over the last month.

| Site | The big number | Beside it |
| --- | --- | --- |
| WiGLE | Wi-Fi networks you found (with GPS) | Bluetooth, cell towers, rank, rank this month, uploads this month and last month, and the day you started |
| WDGWars | Everything you found | Wi-Fi, Bluetooth, aircraft, mesh nodes, badges, your gang, and how many new access points today counts against the daily limit |
| Wardrift | Networks you found | Your character, level, class and faction, routes, threats, streak, coin and what the next level needs |

## Setting it up

- **WiGLE and WDGWars** use the keys you already saved in Settings > [API Keys](Logs-and-uploads.md#uploads). Nothing
  more to do.
- **Wardrift** cannot show your stats to an upload key, so its card asks you to sign in once with your Wardrift
  username and password. The password goes to Wardrift only and is never saved. The app keeps only the sign-in
  Wardrift gives back, and asks again when Wardrift ends it. **Sign out** forgets it.

## How often it reads

The page reads each site when you open it, and again by itself while it stays open: WDGWars and Wardrift every 30
minutes, WiGLE every 3 hours, because WiGLE keeps a tight daily allowance for its API. **Refresh** reads them all now
(at most once a minute). When a site asks the app to wait, or the computer is offline, the card shows the last numbers
it read, marked **Saved**.

The numbers and their growth are kept in `~/.config/quartermaster-desktop/stats.json`, readable by your user alone.
The growth line keeps one point a day, so it starts drawing on the second day you open the page. Hover over it to see
the number on each day.
