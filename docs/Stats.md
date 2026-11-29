# Stats

![Stats](screenshots/stats.png)

The Stats page shows your own numbers on **WiGLE**, **WDGWars** and **Wardrift** side by side, and how each one has
grown over the last month.

| Site | The big number | Beside it |
| --- | --- | --- |
| WiGLE | Wi-Fi networks you found (with GPS) | Bluetooth, cell towers, rank, rank this month, uploads this month and last month, and the day you started |
| WDGWars | Everything you found | Wi-Fi, Bluetooth, aircraft, mesh nodes, badges, your gang, and how many new access points today counts against the daily limit |
| Wardrift | Networks you found | Your character, level, class and faction, routes, threats, streak, coin and what the next level needs |

## What is on it

- **Profile strip**: your name and picture, new finds this week across all sites, your best rank, how many sites are
  connected, and your Wardrift streak.
- **One card per site**: the site's own logo (read from the site and kept in `~/.cache/quartermaster-desktop/art`),
  who you are there, the big number with its gain this week, rank pills with arrows when your rank moves, one
  progress bar, six more numbers, and a growth chart for 7 days, 30 days or everything. Hover over the chart for
  each day's number.
- **Your Wardrift character**: click the small picture next to your name on the Wardrift card, or choose **Show my
  character** in its ⋯ menu. It shows the character's picture when Wardrift sends one (its initials otherwise), name,
  level, class, faction, the experience bar and every other number the character carries.
- **Share**, at the top, saves the page as a picture in `~/quartermaster/reports` and copies it to the clipboard.
- **⋯** on each card: copy its numbers as text, read that site again, open the site, sign out of Wardrift, or copy
  the layout of the site's answer (field names only, no numbers) to send with a bug report.

## Logos

Each site's logo comes from the site itself: the largest icon its web manifest or home page names, or its favicon.
Wardrift's site is a web app whose favicon is not its logo, so for Wardrift the app first looks for the logo picture
that Wardrift's own app draws. Nothing branded ships with the app.

To use a different picture, choose **⋯ → Choose a picture for this logo…** on the card, and **Use … own logo again**
to go back. The picture is kept in `~/.config/quartermaster-desktop/logos` under the site's name (for example
`wardrift.png`), and you can also put one there yourself (PNG, SVG, JPG, WebP, ICO or GIF).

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
