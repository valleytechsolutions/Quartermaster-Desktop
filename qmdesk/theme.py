"""Colours, fonts and the Qt style sheet of the desktop app: a dark console look with one gold accent."""

from PySide6.QtGui import QColor, QFont, QFontDatabase

BG = "#0b0d12"          # window
PANEL = "#12151c"       # cards and side bar
RAISED = "#181c25"      # inputs, table header
LINE = "#232836"
TEXT = "#e6e8ee"
MUTED = "#8a91a3"
FAINT = "#555c6e"
GOLD = "#f5b301"
GOLD_DIM = "#8a6500"
GREEN = "#2fd27a"
AMBER = "#ffb020"
RED = "#ff4d5e"
BLUE = "#4da3ff"
VIOLET = "#a77bff"
CYAN = "#33d6e0"

WIFI_COLOR, BLE_COLOR, BT_COLOR = BLUE, VIOLET, CYAN
TOTAL_COLOR = GOLD      # the Wi-Fi total: apart from the three band colours
# Each Wi-Fi band in a colour of its own, everywhere: counters, the live list and the map.
BAND_24, BAND_5, BAND_6 = "#2fd27a", "#4da3ff", "#ff5ad1"
BAND_COLORS = {"2.4": BAND_24, "5": BAND_5, "6": BAND_6}


def device_color(kind, band=""):
    """Wi-Fi by band, Bluetooth LE violet, classic Bluetooth cyan."""
    if kind == "WIFI":
        return BAND_COLORS.get(band, WIFI_COLOR)
    return BT_COLOR if kind == "BT" else BLE_COLOR


def qcolor(hex_color, alpha=255):
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def mono_font(size=10, bold=False):
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def ui_font(size=10, weight=QFont.Weight.Normal):
    font = QFont()
    font.setFamilies(["Inter", "Cantarell", "Noto Sans", "DejaVu Sans", "Sans Serif"])
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


def rssi_color(rssi):
    """Green for a strong signal through gold and amber to red for a weak one."""
    if rssi is None:
        return FAINT
    if rssi >= -55:
        return GREEN
    if rssi >= -67:
        return GOLD
    if rssi >= -78:
        return AMBER
    return RED


STYLE = """
* { color: %(TEXT)s; }
QMainWindow, QWidget#root { background: %(BG)s; }
QWidget { background: transparent; }
QToolTip { background: %(RAISED)s; color: %(TEXT)s; border: 1px solid %(LINE)s; padding: 4px 6px; }

#sidebar { background: %(PANEL)s; border-right: 1px solid %(LINE)s; }
#brand { color: %(TEXT)s; font-weight: 700; letter-spacing: 1px; }
#brandSub { color: %(MUTED)s; }
QPushButton#nav {
    text-align: left; padding: 8px 14px; border: none; border-radius: 8px; color: %(MUTED)s;
    font-weight: 600;
}
QPushButton#nav:hover { background: %(RAISED)s; color: %(TEXT)s; }
QPushButton#nav:checked { background: #2a2208; color: %(GOLD)s; }
QPushButton#nav[rail="true"] { text-align: center; padding: 2px 0; font-size: 11.5pt; }
QPushButton#logo { background: transparent; border: none; padding: 0; border-radius: 8px; }
QPushButton#logo:hover { background: %(RAISED)s; }
QPushButton#quit { color: %(RED)s; }
QPushButton#quit:hover { background: #3a1016; color: %(RED)s; }
QPushButton#update[available="true"] { color: %(BG)s; background: %(GOLD)s; border-color: %(GOLD)s; }
QPushButton#update[available="true"]:hover { background: #ffc933; }

#topbar { background: %(PANEL)s; border-bottom: 1px solid %(LINE)s; }
#pageTitle { font-weight: 700; }
#chip { background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 11px; padding: 3px 10px;
        color: %(MUTED)s; }
#chipOk { background: #0f2a1c; border: 1px solid #1d5a38; border-radius: 11px; padding: 3px 10px;
          color: %(GREEN)s; }
#chipWarn { background: #2e2208; border: 1px solid #6b4d07; border-radius: 11px; padding: 3px 10px;
            color: %(AMBER)s; }
#chipBad { background: #2e0d12; border: 1px solid #6b1d27; border-radius: 11px; padding: 3px 10px;
           color: %(RED)s; }

#card { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 12px; }
#statValue { font-weight: 700; }
#statLabel { color: %(MUTED)s; font-weight: 600; letter-spacing: 1px; }
#statSub { color: %(FAINT)s; }
#section { color: %(GOLD)s; font-weight: 700; letter-spacing: 1px; }
#stepNumber { color: #1a1300; background: %(GOLD)s; border-radius: 11px; min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; qproperty-alignment: AlignCenter; }
#muted { color: %(MUTED)s; }
#help { color: %(MUTED)s; }

QPushButton {
    background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 8px; padding: 7px 14px; font-weight: 600;
}
QPushButton:hover { border-color: %(FAINT)s; }
QPushButton:pressed { background: %(LINE)s; }
QPushButton:disabled { color: %(FAINT)s; }
QPushButton#primary { background: %(GOLD)s; color: #1a1300; border: 1px solid %(GOLD)s; }
QPushButton#primary:hover { background: #ffc626; }
QPushButton#primary:disabled { background: %(RAISED)s; color: %(FAINT)s; border-color: %(LINE)s; }
QPushButton#danger { background: #3a1016; color: %(RED)s; border: 1px solid #6b1d27; }
QPushButton#danger:hover { background: #4a141c; }
QPushButton#ghostDanger { background: transparent; color: %(MUTED)s; border: 1px solid %(LINE)s; }
QPushButton#ghostDanger:hover { color: %(RED)s; border-color: #6b1d27; }
QToolButton#rotTile { background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 10px; padding: 8px 6px 6px;
    color: %(MUTED)s; font-weight: 600; }
QToolButton#rotTile:hover { border-color: %(FAINT)s; color: %(TEXT)s; }
QToolButton#rotTile:checked { background: #2a2208; border-color: %(GOLD_DIM)s; color: %(GOLD)s; }
QToolButton#rotTile:disabled { color: %(FAINT)s; }
QPushButton#filter { border-radius: 14px; padding: 4px 12px; color: %(MUTED)s; }
QPushButton#filter:checked { background: #2a2208; color: %(GOLD)s; border-color: %(GOLD_DIM)s; }
QPushButton#mapTool { background: rgba(11,13,18,205); border: 1px solid %(LINE)s; border-radius: 13px;
                      padding: 3px 10px; color: %(MUTED)s; font-size: 9pt; }
QPushButton#mapTool:hover { color: %(TEXT)s; border-color: %(FAINT)s; }
QPushButton#mapTool:checked { background: rgba(42,34,8,225); color: %(GOLD)s; border-color: %(GOLD_DIM)s; }
#keyCap { background: %(RAISED)s; border: 1px solid %(LINE)s; border-bottom: 2px solid %(FAINT)s;
          border-radius: 5px; padding: 2px 8px; color: %(GOLD)s; }

QLineEdit, QComboBox, QSpinBox {
    background: %(RAISED)s; border: 1px solid %(LINE)s; border-radius: 8px; padding: 6px 9px;
    selection-background-color: %(GOLD_DIM)s;
}
QLineEdit:focus, QComboBox:focus { border-color: %(GOLD_DIM)s; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: %(RAISED)s; border: 1px solid %(LINE)s;
                              selection-background-color: #2a2208; selection-color: %(GOLD)s; }

QTableView {
    background: %(PANEL)s; alternate-background-color: #141821; border: none; gridline-color: transparent;
    selection-background-color: #2a2208; selection-color: %(GOLD)s;
}
QHeaderView::section {
    background: %(RAISED)s; color: %(MUTED)s; border: none; border-bottom: 1px solid %(LINE)s;
    padding: 6px 8px; font-weight: 700;
}
QTableCornerButton::section { background: %(RAISED)s; border: none; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(LINE)s; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: %(FAINT)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(LINE)s; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QSplitter::handle { background: %(LINE)s; }
QSplitter::handle:vertical { height: 1px; }
QScrollArea { border: none; }
#navArea, #navList { background: transparent; }
QListWidget { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 10px; padding: 4px; }
QListWidget::item { padding: 8px; border-radius: 6px; }
QListWidget::item:selected { background: #2a2208; color: %(GOLD)s; }
QCheckBox::indicator { width: 16px; height: 16px; }

QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: %(MUTED)s; padding: 8px 16px; border: none;
               border-bottom: 2px solid transparent; font-weight: 600; }
QTabBar::tab:hover { color: %(TEXT)s; }
QTabBar::tab:selected { color: %(GOLD)s; border-bottom: 2px solid %(GOLD)s; }

#banner { border-radius: 10px; padding: 0; }
#bannerTitle { font-weight: 700; }
""" % {k: v for k, v in globals().items() if k.isupper() and isinstance(v, str)}
