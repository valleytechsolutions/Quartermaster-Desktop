# Themes

![All eight themes](screenshots/themes.png)

![Settings > Appearance](screenshots/appearance.png)

Choose a theme in **Settings > Appearance**. Every page, the maps, the Recon radar, the charts and the alert banners
follow it. The exported Analyze report keeps its own light and dark looks whatever the app wears, so a shared report
always looks the same.

| Theme | What it is for |
|---|---|
| **Dark** | The standard Quartermaster look and the default: deep blue-black with a gold accent. |
| **Light** | Daylight. White cards on soft grey, a deep gold accent and darker signal colours so everything reads in the sun. Online map tiles are shown as they are, not darkened. |
| **BWM** | Black and red: black glass, one hot red accent, red main roads on the map. Alerts are a warmer vermilion, so an alert never looks like a plain button. |
| **WDGWars** | A cyberpunk night in the WDGWars colours: black with electric blue for everything you press, neon purple for the second voice, magenta and neon green for the rest. |
| **Graphite** | Neutral graphite with a silver accent. Nothing tinted, calm and plain. (Called Dark before 0.2.29.) |
| **Tactical** | Olive drab and sand, the colours of a field kit. Soft on the eyes over a long session. |
| **Arctic** | Blue slate with an ice accent. The Wi-Fi total is white there, so it never looks like the 5 GHz blue. |
| **Night Drive** | For driving after dark: dim, and red wherever it can be, so the screen keeps your night vision and lights the car as little as possible. Band and alert colours are dimmed but kept, so they still mean the same. |

What stays the same in every theme:

- The three Wi-Fi bands, Bluetooth LE, classic Bluetooth and the Wi-Fi total each keep a colour of their own.
- Green, yellow, amber and red still run from a strong signal to a weak one, and red is still an alert.
- Every theme is checked for contrast: body text at least 7:1, secondary text 4.5:1, signal colours 3:1.

## Changing theme

Click a theme. It is saved at once. **Reopen now** closes the app properly and opens it again in the new theme, on
the same page and at the same size, in about two seconds. While a wardrive or Recon runs, the button says **Stop
scan and reopen** and saves the log first; or leave it, and the theme comes on the next time you open the app.

The choice is kept as `"theme"` in `~/.config/quartermaster-desktop/desktop.json` (`default`, `light`, `bwm`,
`wdgwars`, `dark`, `tactical`, `arctic` or `night`).

## Pictures of every page

`tools/themeshots.py` takes a picture of every page, and of every tab of the RTL-SDR page, in every theme, at 960x600 and
in portrait, from the demo:

    QT_QPA_PLATFORM=offscreen python3 tools/themeshots.py /tmp/themes

It also counts any pixel still in the original theme's own colours while another theme is on, which would mean a
colour that missed the theme, and fails if it finds one.

