"""Colours, fonts and the Qt style sheet of the desktop app, in eight themes.

Every page reads its colours from this module (theme.BG, theme.GOLD and so on) when it draws, so a theme is a set of
values for those names. GOLD is the accent of whichever theme is on: gold in Dark (the standard look), red in BWM,
blue in WDGWars, and so on.
The theme is chosen in Settings, kept in desktop.json as "theme", and applied at start, before any page is built.
"""

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

from . import WINDOWS

# What each name is for. Every theme gives all of them; the ones after the blank line are worked out when left out.
TOKENS = ("BG", "PANEL", "RAISED", "LINE", "TEXT", "MUTED", "FAINT", "GOLD", "GOLD_DIM", "ON_ACCENT",
          "ACCENT_HOVER", "ACCENT_TINT", "ALT",
          "GREEN", "AMBER", "RED", "BLUE", "VIOLET", "CYAN", "PINK", "ORANGE", "LIME", "YELLOW",

          "OK_BG", "OK_LINE", "WARN_BG", "WARN_LINE", "BAD_BG", "BAD_LINE", "DANGER_BG", "DANGER_HOVER",
          "TOTAL", "SIG_MID", "MARK_EDGE", "PLAN", "MAP_BG", "MAP_EMPTY", "MAP_GRID", "RADAR_IN", "RADAR_OUT", "TOP_LINE")
MAP_KEYS = ("land", "green", "water", "waterline", "building", "path", "minor", "major", "highway", "rail",
            "boundary", "label", "place", "halo")

THEMES = {
    # The original look, unchanged: a dark console with one gold accent.
    "default": {
        "name": "Dark", "dark": True, "about": "The standard Quartermaster look: blue-black with a gold accent.",
        "BG": "#0b0d12", "PANEL": "#12151c", "RAISED": "#181c25", "LINE": "#232836", "TEXT": "#e6e8ee",
        "MUTED": "#8a91a3", "FAINT": "#555c6e", "GOLD": "#f5b301", "GOLD_DIM": "#8a6500", "ON_ACCENT": "#1a1300",
        "ACCENT_HOVER": "#ffc626", "ACCENT_TINT": "#2a2208", "ALT": "#141821",
        "GREEN": "#2fd27a", "AMBER": "#ffb020", "RED": "#ff4d5e", "BLUE": "#4da3ff", "VIOLET": "#a77bff",
        "CYAN": "#33d6e0", "PINK": "#ff5ad1", "ORANGE": "#ff7a45", "LIME": "#9bd35a", "YELLOW": "#f5b301",
        "OK_BG": "#0f2a1c", "OK_LINE": "#1d5a38", "WARN_BG": "#2e2208", "WARN_LINE": "#6b4d07",
        "BAD_BG": "#2e0d12", "BAD_LINE": "#6b1d27", "DANGER_BG": "#3a1016", "DANGER_HOVER": "#4a141c",
        "SIG_MID": "#f5b301", "MARK_EDGE": "#1a1300", "PLAN": "#c38bff",
        "ALTITUDE": ("#33d6e0", "#b7e34a", "#ffd400", "#ff9a1f", "#ff5ad1", "#a77bff"),
        "MAP_BG": "#0e1118", "MAP_EMPTY": "#10141c", "MAP_GRID": "#1a1f2b", "RADAR_IN": "#141a12",
        "RADAR_OUT": "#0b0d0b", "TILE_SHADE": 120,
        "MAP": {"land": "#151a22", "green": "#17271e", "water": "#0f2a40", "waterline": "#1a4566",
                "building": "#232a36", "path": "#2e3644", "minor": "#3a4354", "major": "#5a6475",
                "highway": "#82692a", "rail": "#3c3f4c", "boundary": "#5c4c70", "label": "#9ea8b6",
                "place": "#d8dee8", "halo": "#0f131a"},
    },
    # Daylight: white cards on soft grey, deep gold for the accent so it reads on white, darker signal colours.
    "light": {
        "name": "Light", "dark": False, "about": "Bright and clear for daylight, a dashboard in the sun.",
        "BG": "#eef0f3", "PANEL": "#ffffff", "RAISED": "#f4f5f8", "LINE": "#d6dae1", "TEXT": "#161a22",
        "MUTED": "#566071", "FAINT": "#8f98a7", "GOLD": "#8c5a00", "GOLD_DIM": "#d3ae62", "ON_ACCENT": "#ffffff",
        "ACCENT_HOVER": "#a36a00", "ACCENT_TINT": "#f6ecd5", "ALT": "#f7f8fa",
        "GREEN": "#12804a", "AMBER": "#b25e00", "RED": "#d0283c", "BLUE": "#1c63cf", "VIOLET": "#7244d2",
        "CYAN": "#0a7d8a", "PINK": "#c0288b", "ORANGE": "#c24e1a", "LIME": "#4f7d12", "YELLOW": "#9a7300",
        "OK_BG": "#e2f3e9", "OK_LINE": "#a6d9bb", "WARN_BG": "#fcefdc", "WARN_LINE": "#edc78c",
        "BAD_BG": "#fce5e8", "BAD_LINE": "#efa9b2", "DANGER_BG": "#fce5e8", "DANGER_HOVER": "#f8d2d8",
        "SIG_MID": "#9a7300", "MARK_EDGE": "#ffffff", "PLAN": "#7a3fd6",
        "MAP_BG": "#e4e7eb", "MAP_EMPTY": "#e9ecf0", "MAP_GRID": "#d6dae0", "RADAR_IN": "#ffffff",
        "RADAR_OUT": "#e9edf2", "TILE_SHADE": 0,
        "MAP": {"land": "#eceee9", "green": "#d3e6cc", "water": "#b3cfe8", "waterline": "#8db3d8",
                "building": "#dcd9d2", "path": "#cfccc4", "minor": "#c1c6cf", "major": "#a7afbb",
                "highway": "#d9a548", "rail": "#b3aec0", "boundary": "#b394d0", "label": "#4b5361",
                "place": "#1d2330", "halo": "#f7f8f6"},
    },
    # Night work: neutral graphite with a silver accent, nothing tinted.
    "dark": {
        "name": "Graphite", "dark": True, "about": "Neutral graphite with a silver accent. Calm and plain.",
        "BG": "#101113", "PANEL": "#17181b", "RAISED": "#1f2125", "LINE": "#2b2e34", "TEXT": "#ececee",
        "MUTED": "#9b9fa8", "FAINT": "#60646d", "GOLD": "#e6e8ec", "GOLD_DIM": "#6b6f78", "ON_ACCENT": "#111214",
        "ACCENT_HOVER": "#ffffff", "ACCENT_TINT": "#2a2c31", "ALT": "#1a1b1f",
        "GREEN": "#2fd27a", "AMBER": "#ffb020", "RED": "#ff4d5e", "BLUE": "#4da3ff", "VIOLET": "#a77bff",
        "CYAN": "#33d6e0", "PINK": "#ff5ad1", "ORANGE": "#ff7a45", "LIME": "#9bd35a", "YELLOW": "#f5c518",
        "SIG_MID": "#f5c518", "MARK_EDGE": "#111214", "PLAN": "#c38bff", "RADAR_IN": "#1b1c1f",
        "RADAR_OUT": "#0f1012", "TILE_SHADE": 130,
        "MAP": {"land": "#18191c", "green": "#1a241d", "water": "#13222f", "waterline": "#21374c",
                "building": "#25272c", "path": "#303238", "minor": "#3c3f46", "major": "#5b5f68",
                "highway": "#7d6b3a", "rail": "#3d3e44", "boundary": "#5a5266", "label": "#a3a6ad",
                "place": "#e2e3e6", "halo": "#111214"},
    },
    # Black and red, and nothing else: black glass, one hot red accent, red main roads on the map. Alerts are a
    # warmer vermilion, so an alert never looks like a plain button.
    "bwm": {
        "name": "BWM", "dark": True, "about": "Black and red. Black glass with a hot red accent.",
        "BG": "#070707", "PANEL": "#0f0f10", "RAISED": "#18181a", "LINE": "#33191d", "TEXT": "#f2f2f2",
        "MUTED": "#aaa4a5", "FAINT": "#6b6566", "GOLD": "#ff1f3d", "GOLD_DIM": "#7d0f1e", "ON_ACCENT": "#0a0000",
        "ACCENT_HOVER": "#ff5269", "ACCENT_TINT": "#2a0a0f", "ALT": "#131314",
        "GREEN": "#2fd27a", "AMBER": "#ffb020", "RED": "#ff6a3d", "BLUE": "#4da3ff", "VIOLET": "#b388ff",
        "CYAN": "#33d6e0", "PINK": "#ff5ad1", "ORANGE": "#ff9a52", "LIME": "#9bd35a", "YELLOW": "#f5d000",
        "TOP_LINE": "#a3152a", "SIG_MID": "#f5d000", "MARK_EDGE": "#0a0000", "PLAN": "#c38bff",
        "RADAR_IN": "#190a0d", "RADAR_OUT": "#070707", "TILE_SHADE": 150,
        "MAP": {"land": "#0e0e0f", "green": "#101511", "water": "#0a1017", "waterline": "#16222e",
                "building": "#1a1a1c", "path": "#262628", "minor": "#343437", "major": "#56565b",
                "highway": "#a3152a", "rail": "#2e2e31", "boundary": "#5e2a31", "label": "#aaa4a5",
                "place": "#f0f0f0", "halo": "#070707"},
    },
    # WDGWars as a cyberpunk night: black with electric blue for everything you press and neon purple for the
    # second voice (the rule under the top bar, Bluetooth, main roads), magenta and neon green for the rest. Our
    # own layout; only the colours are borrowed.
    "wdgwars": {
        "name": "WDGWars", "dark": True, "about": "Cyberpunk black with electric blue and neon purple.",
        "BG": "#04040a", "PANEL": "#0a0b17", "RAISED": "#121427", "LINE": "#25214d", "TEXT": "#e9ecff",
        "MUTED": "#a4a9d1", "FAINT": "#5e6292", "GOLD": "#2aa9ff", "GOLD_DIM": "#17508a", "ON_ACCENT": "#020814",
        "ACCENT_HOVER": "#6cc4ff", "ACCENT_TINT": "#17103d", "ALT": "#0d0e1d",
        "GREEN": "#39ff88", "AMBER": "#ffb020", "RED": "#ff3b5c", "BLUE": "#6a7dff", "VIOLET": "#b65cff",
        "CYAN": "#38e8ff", "PINK": "#ff2e88", "ORANGE": "#ff7a45", "LIME": "#9dff5a", "YELLOW": "#ffe650",
        "TOTAL": "#e9ecff", "TOP_LINE": "#9b4dff", "SIG_MID": "#ffe650", "MARK_EDGE": "#04040a", "PLAN": "#ff3df0",
        "RADAR_IN": "#0d0f28", "RADAR_OUT": "#04040a", "TILE_SHADE": 145,
        "MESHTASTIC": "#39ff88", "MESHCORE": "#ffb020",
        "MAP": {"land": "#090a15", "green": "#0b1820", "water": "#07132e", "waterline": "#143070",
                "building": "#12142a", "path": "#1c1f3d", "minor": "#272b55", "major": "#3b4080",
                "highway": "#8a45e0", "rail": "#232546", "boundary": "#7a2fb3", "label": "#8f97c9",
                "place": "#e9ecff", "halo": "#04040a"},
    },
    # Field kit: olive drab and sand, the colours of a recon case.
    "tactical": {
        "name": "Tactical", "dark": True, "about": "Olive drab and sand, like a field kit. Easy on the eyes.",
        "BG": "#101109", "PANEL": "#171912", "RAISED": "#1f2219", "LINE": "#2f3326", "TEXT": "#ebe7d8",
        "MUTED": "#a39f89", "FAINT": "#656350", "GOLD": "#dcc58b", "GOLD_DIM": "#7d6f45", "ON_ACCENT": "#1a1608",
        "ACCENT_HOVER": "#ead59f", "ACCENT_TINT": "#2c2a1b", "ALT": "#1a1c14",
        "GREEN": "#5fcc6e", "AMBER": "#f0a23a", "RED": "#ef5a4c", "BLUE": "#5aa2e6", "VIOLET": "#a88be0",
        "CYAN": "#4cc7c2", "PINK": "#e26bb8", "ORANGE": "#e2733a", "LIME": "#a9c94a", "YELLOW": "#e3c04a",
        "SIG_MID": "#e3c04a", "MARK_EDGE": "#1a1608", "PLAN": "#b89be6", "RADAR_IN": "#1a1d12",
        "RADAR_OUT": "#0e0f0a", "TILE_SHADE": 135,
        "MAP": {"land": "#171912", "green": "#1d2617", "water": "#142229", "waterline": "#223a44",
                "building": "#24271c", "path": "#31352a", "minor": "#3f4435", "major": "#5e6450",
                "highway": "#8a7a45", "rail": "#3a3c31", "boundary": "#66604a", "label": "#a8a48e",
                "place": "#e6e2cf", "halo": "#101109"},
    },
    # Cold and crisp: blue slate with an ice accent. The Wi-Fi total is white, apart from the 5 GHz blue.
    "arctic": {
        "name": "Arctic", "dark": True, "about": "Blue slate with an ice accent. Crisp and cool.",
        "BG": "#0c1219", "PANEL": "#121a23", "RAISED": "#19232e", "LINE": "#253241", "TEXT": "#e6eef6",
        "MUTED": "#91a3b7", "FAINT": "#56677a", "GOLD": "#a9d8ff", "GOLD_DIM": "#3f6584", "ON_ACCENT": "#08131d",
        "ACCENT_HOVER": "#c6e6ff", "ACCENT_TINT": "#1a2d3e", "ALT": "#151e28",
        "GREEN": "#34d399", "AMBER": "#fbb43c", "RED": "#ff5c6c", "BLUE": "#3f86ff", "VIOLET": "#a78bfa",
        "CYAN": "#38d9e6", "PINK": "#f472c6", "ORANGE": "#ff8a5b", "LIME": "#a3d977", "YELLOW": "#f5cf4a",
        "TOTAL": "#e6eef6", "SIG_MID": "#f5cf4a", "MARK_EDGE": "#08131d", "PLAN": "#c4a7ff",
        "RADAR_IN": "#122030", "RADAR_OUT": "#0b1118", "TILE_SHADE": 130,
        "MAP": {"land": "#111a23", "green": "#13241f", "water": "#0b2136", "waterline": "#17395a",
                "building": "#1c2835", "path": "#263445", "minor": "#314255", "major": "#4d6178",
                "highway": "#6f8fb0", "rail": "#2c3846", "boundary": "#4d5f7a", "label": "#9fb2c6",
                "place": "#e3ecf5", "halo": "#0c1219"},
    },
    # Driving at night: dim, and red where it can be, so the screen keeps your night vision and lights the car
    # less. Band and alert colours are dimmed but kept, so they still mean the same.
    "night": {
        "name": "Night Drive", "dark": True, "about": "Dim and red to keep your night vision on a night drive.",
        "BG": "#070404", "PANEL": "#0e0807", "RAISED": "#160c0b", "LINE": "#2a1715", "TEXT": "#e3a69c",
        "MUTED": "#b5736a", "FAINT": "#6e3d37", "GOLD": "#e0502f", "GOLD_DIM": "#7a2a1a", "ON_ACCENT": "#140303",
        "ACCENT_HOVER": "#ee6646", "ACCENT_TINT": "#2c0f0a", "ALT": "#110a09",
        "GREEN": "#45a565", "AMBER": "#cf8f32", "RED": "#ff4040", "BLUE": "#4d82c6", "VIOLET": "#8b68c4",
        "CYAN": "#36a3a6", "PINK": "#c24f97", "ORANGE": "#d16a2f", "LIME": "#8aa63a", "YELLOW": "#cfa63a",
        "SIG_MID": "#cfa63a", "MARK_EDGE": "#140303", "PLAN": "#9a77cc", "RADAR_IN": "#170807",
        "RADAR_OUT": "#070404", "TILE_SHADE": 175, "HEAT_LEVEL": 0.62, "MESHTASTIC": "#4f9e68",
        "MESHCORE": "#c47a2a",
        "MAP": {"land": "#0d0807", "green": "#10120a", "water": "#0a0d14", "waterline": "#161c2b",
                "building": "#170e0d", "path": "#231413", "minor": "#2f1b19", "major": "#4b2925",
                "highway": "#6b3a1f", "rail": "#271715", "boundary": "#3d2226", "label": "#ad6a60",
                "place": "#d9978c", "halo": "#070404"},
    },
}
ORDER = ("default", "light", "bwm", "wdgwars", "dark", "tactical", "arctic", "night")
DEFAULT = "default"


def mix(a, b, t):
    """The colour t of the way from b to a (t=1 is a)."""
    ca, cb = QColor(a), QColor(b)
    return "#%02x%02x%02x" % tuple(round(x * t + y * (1 - t)) for x, y in
                                   ((ca.red(), cb.red()), (ca.green(), cb.green()), (ca.blue(), cb.blue())))


def rgb(hex_color):
    c = QColor(hex_color)
    return "%d,%d,%d" % (c.red(), c.green(), c.blue())


def palette(key):
    """Every value of a theme, the left-out ones worked out from the rest. Unknown names give the default."""
    t = dict(THEMES.get(key) or THEMES[DEFAULT])
    t["MAP"] = dict(t["MAP"])
    panel = t["PANEL"]
    for name, colour in (("OK", "GREEN"), ("WARN", "AMBER"), ("BAD", "RED")):
        t.setdefault(name + "_BG", mix(t[colour], panel, 0.13))
        t.setdefault(name + "_LINE", mix(t[colour], panel, 0.36))
    t.setdefault("DANGER_BG", mix(t["RED"], panel, 0.17))
    t.setdefault("DANGER_HOVER", mix(t["RED"], panel, 0.25))
    t.setdefault("TOTAL", t["GOLD"])
    t.setdefault("TOP_LINE", t["LINE"])         # the rule under the top bar
    t.setdefault("HEAT_LEVEL", 1.0)
    # The two LoRa mesh networks: Meshtastic green and MeshCore orange, darker on a light theme.
    t.setdefault("MESHTASTIC", "#67ea94" if t["dark"] else "#16834a")
    t.setdefault("MESHCORE", "#ff9a1f" if t["dark"] else "#b25c00")   # how bright the heat map is: the night theme turns it down
    # Military and other state aircraft: green, a colour of their own, apart from the type and height colours.
    t.setdefault("MILITARY", t["GREEN"])
    # Aircraft by height, low to high: cyan, lime, yellow, orange, pink, violet (green is military's).
    t.setdefault("ALTITUDE", tuple(t[k] for k in ("CYAN", "LIME", "YELLOW", "ORANGE", "PINK", "VIOLET")))
    t.setdefault("MAP_BG", mix(t["MAP"]["land"], t["BG"], 0.45))
    t.setdefault("MAP_EMPTY", mix(t["MAP"]["land"], t["BG"], 0.7))
    t.setdefault("MAP_GRID", mix(t["LINE"], t["MAP_EMPTY"], 0.55))
    t["BAND_24"], t["BAND_5"], t["BAND_6"] = t["GREEN"], t["BLUE"], t["PINK"]
    t["WIFI_COLOR"], t["BLE_COLOR"], t["BT_COLOR"] = t["BLUE"], t["VIOLET"], t["CYAN"]
    t["TOTAL_COLOR"] = t["TOTAL"]
    t["BG_RGB"], t["PANEL_RGB"], t["ACCENT_TINT_RGB"] = rgb(t["BG"]), rgb(t["PANEL"]), rgb(t["ACCENT_TINT"])
    t["RAISED_RGB"] = rgb(t["RAISED"])
    return t


def names():
    """(key, shown name, one line about it) of every theme, in the order Settings shows them."""
    return [(k, THEMES[k]["name"], THEMES[k]["about"]) for k in ORDER]


# The colours themselves, set by apply() below from the theme that is on.
BG = PANEL = RAISED = LINE = TEXT = MUTED = FAINT = GOLD = GOLD_DIM = ON_ACCENT = ACCENT_HOVER = \
    ACCENT_TINT = ALT = GREEN = AMBER = RED = BLUE = VIOLET = CYAN = PINK = ORANGE = LIME = YELLOW = OK_BG = \
    OK_LINE = WARN_BG = WARN_LINE = BAD_BG = BAD_LINE = DANGER_BG = DANGER_HOVER = TOTAL = SIG_MID = MARK_EDGE = \
    PLAN = MAP_BG = MAP_EMPTY = MAP_GRID = RADAR_IN = RADAR_OUT = BAND_24 = BAND_5 = BAND_6 = WIFI_COLOR = \
    BLE_COLOR = BT_COLOR = TOTAL_COLOR = BG_RGB = PANEL_RGB = ACCENT_TINT_RGB = RAISED_RGB = MESHTASTIC = MESHCORE = ""
# Filled by apply() too; these dictionaries keep their identity, so a module holding one sees the new values.
BAND_COLORS = {}
MAP = {}
NAME = DEFAULT
DARK = True
TILE_SHADE = 120
ALTITUDE = ()
HEAT_LEVEL = 1.0


def device_color(kind, band=""):
    """Wi-Fi by band, Bluetooth LE violet, classic Bluetooth cyan."""
    if kind == "WIFI":
        return BAND_COLORS.get(band, WIFI_COLOR)
    return BT_COLOR if kind == "BT" else BLE_COLOR


def lit_cards(t):
    """The counters of a running drive, lit="total" and so on: an edge and a little light from above in their colour."""
    out = []
    for name, token in (("total", "TOTAL"), ("ble", "VIOLET"), ("green", "GREEN"), ("amber", "AMBER")):
        ink = rgb(t[token])
        out.append('#card[lit="%s"] { border: 1px solid rgba(%s,120); background: qlineargradient(x1:0, y1:0, x2:0, '
                   'y2:1, stop:0 rgba(%s,38), stop:0.9 %s); }\n' % (name, ink, ink, t["PANEL"]))
    return "".join(out)


def qcolor(hex_color, alpha=255):
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def mono_font(size=10, bold=False):
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


FONTS = Path(__file__).resolve().parent.parent / "engine" / "quartermaster" / "assets" / "fonts"


def load_fonts(folder=FONTS, database=QFontDatabase):
    """Registers the Inter that ships with the app when this computer has none. The app is laid out in Inter: in the
    wider face a desktop would put in its place (Adwaita Sans on Omarchy) the side bar and the Recon key outgrow their
    boxes. A system Inter is left to do the job. Windows keeps its own face. Returns the families added."""
    if WINDOWS or "Inter" in database.families():
        return []
    added = set()
    for path in sorted(Path(folder).glob("Inter-*.otf")):
        font_id = database.addApplicationFont(str(path))
        if font_id >= 0:
            added.update(database.applicationFontFamilies(font_id))
    return sorted(added)


def ui_font(size=10, weight=QFont.Weight.Normal):
    font = QFont()
    font.setFamilies(["Inter", "Cantarell", "Noto Sans", "DejaVu Sans", "Sans Serif"])
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


def rssi_color(rssi):
    """Green for a strong signal through yellow and amber to red for a weak one."""
    if rssi is None:
        return FAINT
    if rssi >= -55:
        return GREEN
    if rssi >= -67:
        return SIG_MID
    if rssi >= -78:
        return AMBER
    return RED


STYLE_TEMPLATE = """
* { color: %(TEXT)s; }
QWidget { background: transparent; }
/* After the QWidget rule on purpose: both are type selectors, so the later one wins. With them the other way round
   every dialog and message box was a see-through window, and the compositor showed whatever was last behind it
   (it flickered between the app and the desktop). */
QMainWindow, QWidget#root, QDialog, QMessageBox { background: %(BG)s; }
QToolTip { background: %(RAISED)s; color: %(TEXT)s; border: 1px solid %(LINE)s; padding: 4px 6px; }

#sidebar { background: %(PANEL)s; border-right: 1px solid %(LINE)s; }
#brand { color: %(TEXT)s; font-weight: 700; letter-spacing: 1px; }
#brandSub { color: %(MUTED)s; }
QPushButton#nav {
    text-align: left; padding: 8px 14px; border: none; border-radius: 8px; color: %(MUTED)s;
    font-weight: 600;
}
QPushButton#nav:hover { background: %(RAISED)s; color: %(TEXT)s; }
QPushButton#nav:checked { background: %(ACCENT_TINT)s; color: %(GOLD)s; }
QPushButton#nav[rail="true"] { padding: 2px 0; }
QPushButton#logo { background: transparent; border: none; padding: 0; border-radius: 8px; }
QPushButton#logo:hover { background: %(RAISED)s; }
QPushButton#quit { color: %(RED)s; }
QPushButton#quit:hover { background: %(DANGER_BG)s; color: %(RED)s; }
QPushButton#update[available="true"] { color: %(ON_ACCENT)s; background: %(GOLD)s; border-color: %(GOLD)s; }
QPushButton#update[available="true"]:hover { background: %(ACCENT_HOVER)s; }

#topbar { background: %(PANEL)s; border-bottom: 1px solid %(TOP_LINE)s; }
#pageTitle { font-weight: 700; }
#chip { background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 11px; padding: 3px 10px;
        color: %(MUTED)s; }
#chipOk { background: %(OK_BG)s; border: 1px solid %(OK_LINE)s; border-radius: 11px; padding: 3px 10px;
          color: %(GREEN)s; }
#chipWarn { background: %(WARN_BG)s; border: 1px solid %(WARN_LINE)s; border-radius: 11px; padding: 3px 10px;
            color: %(AMBER)s; }
#chipBad { background: %(BAD_BG)s; border: 1px solid %(BAD_LINE)s; border-radius: 11px; padding: 3px 10px;
           color: %(RED)s; }

#card { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 12px; }
%(LIT)s#card[overlay="true"] { background: rgba(%(PANEL_RGB)s,228); }
#statValue { font-weight: 700; }
#statLabel { color: %(MUTED)s; font-weight: 600; letter-spacing: 1px; }
#statSub { color: %(FAINT)s; }
#section { color: %(GOLD)s; font-weight: 700; letter-spacing: 1px; }
#stepNumber { color: %(ON_ACCENT)s; background: %(GOLD)s; border-radius: 11px; min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; qproperty-alignment: AlignCenter; }
#muted { color: %(MUTED)s; }
#help { color: %(MUTED)s; }

QPushButton {
    background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 8px; padding: 7px 14px; font-weight: 600;
}
QPushButton:hover { border-color: %(FAINT)s; }
QPushButton:pressed { background: %(LINE)s; }
QPushButton:disabled { color: %(FAINT)s; }
QPushButton#primary { background: %(GOLD)s; color: %(ON_ACCENT)s; border: 1px solid %(GOLD)s; }
QPushButton#primary:hover { background: %(ACCENT_HOVER)s; }
QPushButton#primary:disabled { background: %(RAISED)s; color: %(FAINT)s; border-color: %(LINE)s; }
QPushButton#danger { background: %(DANGER_BG)s; color: %(RED)s; border: 1px solid %(BAD_LINE)s; }
QPushButton#danger:hover { background: %(DANGER_HOVER)s; }
QPushButton#ghostDanger { background: transparent; color: %(MUTED)s; border: 1px solid %(LINE)s; }
QPushButton#ghostDanger:hover { color: %(RED)s; border-color: %(BAD_LINE)s; }
QToolButton#rotTile { background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 10px; padding: 8px 6px 6px;
    color: %(MUTED)s; font-weight: 600; }
QToolButton#rotTile:hover { border-color: %(FAINT)s; color: %(TEXT)s; }
QToolButton#rotTile:checked { background: %(ACCENT_TINT)s; border-color: %(GOLD_DIM)s; color: %(GOLD)s; }
QToolButton#rotTile:disabled { color: %(FAINT)s; }
QPushButton#tab { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                  padding: 8px 2px; color: %(MUTED)s; font-weight: 600; }
QPushButton#tab:hover { color: %(TEXT)s; }
QPushButton#tab:checked { color: %(GOLD)s; border-bottom: 2px solid %(GOLD)s; }
#tabRow { border: none; border-bottom: 1px solid %(LINE)s; }
QPushButton#filter { border-radius: 14px; padding: 4px 12px; color: %(MUTED)s; }
QPushButton#filter:checked { background: %(ACCENT_TINT)s; color: %(GOLD)s; border-color: %(GOLD_DIM)s; }
QPushButton#mapTool { background: rgba(%(BG_RGB)s,205); border: 1px solid %(LINE)s; border-radius: 13px;
                      padding: 3px 10px; color: %(MUTED)s; font-size: 9pt; }
QPushButton#mapTool:hover { color: %(TEXT)s; border-color: %(FAINT)s; }
QPushButton#mapTool:checked { background: rgba(%(ACCENT_TINT_RGB)s,225); color: %(GOLD)s; border-color: %(GOLD_DIM)s; }
#keyCap { background: %(RAISED)s; border: 1px solid %(LINE)s; border-bottom: 2px solid %(FAINT)s;
          border-radius: 5px; padding: 2px 8px; color: %(GOLD)s; }

QLineEdit, QComboBox, QSpinBox, QDateTimeEdit {
    background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 8px; padding: 6px 9px;
    selection-background-color: %(GOLD_DIM)s;
}
QLineEdit:focus, QComboBox:focus, QDateTimeEdit:focus { border-color: %(GOLD_DIM)s; }
QComboBox::drop-down, QDateTimeEdit::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: %(RAISED)s; border: 1px solid %(LINE)s;
                              selection-background-color: %(ACCENT_TINT)s; selection-color: %(GOLD)s; }

QTableView {
    background: %(PANEL)s; alternate-background-color: %(ALT)s; border: none; gridline-color: transparent;
    selection-background-color: %(ACCENT_TINT)s; selection-color: %(GOLD)s;
}
QHeaderView::section {
    background: %(RAISED)s; color: %(MUTED)s; border: none; border-bottom: 1px solid %(LINE)s;
    padding: 6px 8px; font-weight: 700;
}
QTableCornerButton::section { background: %(RAISED)s; border: none; }

QSlider { min-height: 26px; }
QSlider::groove:horizontal { height: 6px; background: %(LINE)s; border-radius: 3px; }
QSlider::sub-page:horizontal { background: %(GOLD)s; border-radius: 3px; }
QSlider::handle:horizontal { background: %(TEXT)s; border: 2px solid %(GOLD)s; width: 18px; height: 18px;
                             margin: -8px 0; border-radius: 11px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(LINE)s; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: %(FAINT)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(LINE)s; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QSplitter::handle { background: %(LINE)s; }
QSplitter::handle:vertical { height: 1px; }
QSplitter#gapSplit::handle { background: transparent; }
QSplitter#mapSplit::handle:vertical { height: 16px; background: transparent; }
QScrollArea { border: none; }
#navArea, #navList { background: transparent; }
QListWidget { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 10px; padding: 4px; }
QListWidget::item { padding: 8px; border-radius: 6px; }
QListWidget::item:selected { background: %(ACCENT_TINT)s; color: %(GOLD)s; }
QCheckBox::indicator { width: 16px; height: 16px; }

QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: %(MUTED)s; padding: 8px 16px; border: none;
               border-bottom: 2px solid transparent; font-weight: 600; }
QTabBar::tab:hover { color: %(TEXT)s; }
QTabBar::tab:selected { color: %(GOLD)s; border-bottom: 2px solid %(GOLD)s; }

#banner { border-radius: 10px; padding: 0; }
#bannerTitle { font-weight: 700; }
QMenu { background: %(RAISED)s; border: 1px solid %(LINE)s; padding: 4px; }
QMenu::item { padding: 5px 18px 5px 12px; border-radius: 5px; }
QMenu::item:selected { background: %(ACCENT_TINT)s; color: %(GOLD)s; }
QMenu::item:disabled { color: %(FAINT)s; }
QMenu::separator { height: 1px; background: %(LINE)s; margin: 4px 6px; }

#themeCard { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 12px; }
#themeCard:hover { border-color: %(FAINT)s; }
#themeCard:focus { border-color: %(GOLD_DIM)s; }
#themeCard[chosen="true"] { border: 2px solid %(GOLD)s; }
"""


def style(t):
    """The Qt style sheet for a theme's values."""
    words = {k: v for k, v in t.items() if isinstance(v, str)}
    return STYLE_TEMPLATE % dict(words, LIT=lit_cards(t))


def qt_palette(t=None):
    """The same colours for what the style sheet does not reach: dialogs, menus and the system's own widgets."""
    t = t or palette(NAME)
    pal = QPalette()
    R = QPalette.ColorRole
    for role, key in ((R.Window, "BG"), (R.WindowText, "TEXT"), (R.Base, "RAISED"), (R.AlternateBase, "ALT"),
                      (R.Text, "TEXT"), (R.Button, "RAISED"), (R.ButtonText, "TEXT"), (R.BrightText, "TEXT"),
                      (R.ToolTipBase, "RAISED"), (R.ToolTipText, "TEXT"), (R.Highlight, "ACCENT_TINT"),
                      (R.HighlightedText, "GOLD"), (R.Link, "GOLD"), (R.PlaceholderText, "FAINT"),
                      (R.Light, "LINE"), (R.Midlight, "LINE"), (R.Mid, "FAINT"), (R.Dark, "PANEL"),
                      (R.Shadow, "BG")):
        pal.setColor(role, QColor(t[key]))
    for role in (R.WindowText, R.Text, R.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["FAINT"]))
    return pal


def apply(key):
    """Makes a theme the one every page draws with. Unknown names give the default. Returns the key used."""
    global STYLE, NAME, DARK, TILE_SHADE, ALTITUDE, HEAT_LEVEL
    key = key if key in THEMES else DEFAULT
    t = palette(key)
    for k, v in t.items():
        if k.isupper() and isinstance(v, str):
            globals()[k] = v
    BAND_COLORS.clear()
    BAND_COLORS.update({"2.4": t["BAND_24"], "5": t["BAND_5"], "6": t["BAND_6"]})
    MAP.clear()
    MAP.update(t["MAP"])
    NAME, DARK, TILE_SHADE, ALTITUDE, HEAT_LEVEL = key, t["dark"], t["TILE_SHADE"], t["ALTITUDE"], t["HEAT_LEVEL"]
    STYLE = style(t)
    return key


class Tokens(dict):
    """A table of colours by theme name, such as {"bad": "RED"}, that answers with the colour of the theme that is
    on whenever it is read, so a table made when a module loads never goes stale."""

    def __getitem__(self, key):
        return globals()[dict.__getitem__(self, key)]

    def get(self, key, default=None):
        return self[key] if key in self else default

    def values(self):
        return [self[k] for k in self]

    def items(self):
        return [(k, self[k]) for k in self]


class using:
    """`with theme.using("default"):` draws with another theme for a moment, then puts the one that was on back.
    The exported report uses it, so it looks the same whichever theme the app wears. The map colours (MAP) are left
    alone, because the map draws its tiles in a thread of its own."""

    def __init__(self, key):
        self.key = key

    def __enter__(self):
        self.saved = {k: v for k, v in globals().items() if k.isupper() and isinstance(v, (str, int, float, tuple, bool))
                      and k != "MAP"}
        self.bands, self.map = dict(BAND_COLORS), dict(MAP)
        apply(self.key)
        MAP.clear()
        MAP.update(self.map)
        return self

    def __exit__(self, *exc):
        globals().update(self.saved)
        BAND_COLORS.clear()
        BAND_COLORS.update(self.bands)
        return False


def apply_saved(prefs=None):
    """The theme kept in desktop.json, or the one named by QMDESK_THEME (for screenshots and tests)."""
    import os
    key = os.environ.get("QMDESK_THEME", "")
    if not key:
        if prefs is None:
            from .prefs import Prefs
            prefs = Prefs()
        key = prefs.get("theme", DEFAULT)
    return apply(key)


apply(DEFAULT)
