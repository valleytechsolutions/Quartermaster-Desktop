# Screen rotation

![The Wardrive page on a portrait screen](screenshots/wardrive-portrait.png)

Quartermaster Desktop works whichever way up the screen is: a laptop with a screen that turns or folds back, a
tablet, a cyberdeck with its panel mounted on its side, or a small 480 x 800 touch screen. Every page fits itself to
the shape of the window, so nothing is cut off and nothing scrolls sideways.

## Turning the screen

**Settings > Display > Screen rotation**, or **Ctrl+Shift+R** from any page to turn a quarter clockwise.

| Choice | What it does |
| --- | --- |
| Leave it to the system | The default. The app never touches the screen. |
| Automatic (sensor) | Follows the tilt sensor of a convertible or tablet. The screen turns once the device has been held a new way for a moment, and not while it lies flat. |
| Landscape 0° | The usual way up. |
| Portrait right 90° | The top of the picture on the right edge of the panel. |
| Landscape flipped 180° | Upside down. |
| Portrait left 270° | The top of the picture on the left edge of the panel. |

The four tiles under the choice show each way up, drawn as the screen will stand, with a gold edge where the top of
the picture goes. A turn you pick is kept and put back the next time the app opens.

After a turn picked by hand, a card asks **Keep** or **Turn back**. If nobody answers in 15 seconds the screen turns
back by itself, so a wrong turn can never leave you stuck. Enter keeps it, Esc turns back.

The whole desktop turns, not only the app, through the desktop's own display tool, the same way its settings would:

| Desktop | Tool |
| --- | --- |
| KDE Plasma (Parrot KDE), Wayland or X11 | `kscreen-doctor` |
| labwc and Wayfire (Raspberry Pi OS), sway, river | `wlr-randr` |
| Xfce (Kali), MATE (Parrot), Cinnamon, LXDE, i3, GNOME on X11 | `xrandr`, and the touch screen or pen is mapped again with `xinput` |
| GNOME on Wayland (Debian, Ubuntu) | Turned in GNOME's own settings: **Open display settings**, then Orientation |

The line under the tiles says which tool is used, and what went wrong if a turn did not work. If no tool is found,
install `x11-xserver-utils` (X11) or `wlr-randr` (wlroots Wayland).

Automatic reads the tilt sensor through `iio-sensor-proxy` when it runs (most desktops start it), or straight from
the kernel's accelerometer. If your desktop already turns the screen by itself (Plasma and GNOME do on many
convertibles), leave the app on **Leave it to the system**: the pages follow either way.

## How the pages fit

The window decides a shape from its size, and every page lays itself out for it:

- **Wide** (a landscape laptop): side by side, as in the other screenshots.
- **Narrow** (any portrait screen, or a window under 640 pixels wide): the side bar puts each page's name under its icon, the status chips
  get a row of their own under the page title when they need it, counters go in even rows (two rows of three, not five
  and one), and side-by-side parts go under each other with the map or radar on top: the Recon radar above its lists,
  the Foxhunt map above the device list, the Aircraft map above the plane list, the Plan map above its plans, the
  Stats sites one under another. Settings put each setting's help under its name.
- **Short** (a landscape screen under 500 pixels high, like 800 x 480): side by side, with the counters in one compact
  row and the radar and graphs smaller, so the maps keep their room.

Tables show the columns that fit, the most useful first, and never scroll sideways. A long status ends in … with the
whole of it in its tool tip.

![Recon on a portrait screen](screenshots/recon-portrait.png)
