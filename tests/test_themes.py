"""Themes: every theme complete and readable, the original look unchanged, the picker in Settings, and reopening."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import charts, theme
from qmdesk.core import Controller
from qmdesk.prefs import Prefs

HERE = Path(__file__).resolve().parent.parent
STATUS = ("GREEN", "AMBER", "RED", "BLUE", "VIOLET", "CYAN", "PINK", "ORANGE", "LIME", "YELLOW", "MESHTASTIC",
          "MESHCORE")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def original_theme():
    theme.apply(theme.DEFAULT)
    yield
    theme.apply(theme.DEFAULT)


def contrast(a, b):
    def lum(colour):
        c = QColor(colour)
        parts = []
        for v in (c.redF(), c.greenF(), c.blueF()):
            parts.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_eight_themes_in_order():
    """The four asked for first (Dark is the standard look, Light, BWM in black and red, WDGWars in blue and purple),
    then the rest."""
    assert theme.ORDER == ("default", "light", "bwm", "wdgwars", "dark", "tactical", "arctic", "night")
    assert set(theme.ORDER) == set(theme.THEMES)
    assert [n for _k, n, _a in theme.names()] == ["Dark", "Light", "BWM", "WDGWars", "Graphite", "Tactical", "Arctic",
                                                   "Night Drive"]


def hue(colour):
    return QColor(colour).hslHueF() * 360


def test_bwm_is_black_and_red_and_wdgwars_is_blue_and_purple():
    bwm = theme.palette("bwm")
    assert QColor(bwm["BG"]).lightnessF() < 0.05 and QColor(bwm["PANEL"]).lightnessF() < 0.08
    assert hue(bwm["GOLD"]) > 340 or hue(bwm["GOLD"]) < 10                 # the accent is red
    assert bwm["RED"].lower() != bwm["GOLD"].lower()                       # and an alert is not the accent
    wars = theme.palette("wdgwars")
    assert QColor(wars["BG"]).lightnessF() < 0.05
    assert 195 <= hue(wars["GOLD"]) <= 225                                 # electric blue
    assert 255 <= hue(wars["VIOLET"]) <= 290 and 255 <= hue(wars["TOP_LINE"]) <= 290     # neon purple


@pytest.mark.parametrize("key", theme.ORDER)
def test_every_theme_is_complete(key):
    t = theme.palette(key)
    for name in theme.TOKENS:
        assert QColor(t[name]).isValid(), (key, name)
    assert set(t["MAP"]) == set(theme.MAP_KEYS)
    assert all(QColor(v).isValid() for v in t["MAP"].values())
    assert len(t["ALTITUDE"]) == 6
    theme.apply(key)
    assert "%(" not in theme.STYLE and theme.NAME == key
    # Nothing the style sheet names is left blank.
    assert ": ;" not in theme.STYLE and "rgba(," not in theme.STYLE


@pytest.mark.parametrize("key", theme.ORDER)
def test_every_theme_reads_well(key):
    """WCAG contrast: body text at least 7:1 (Night Drive, dimmed on purpose, 9:1 over its black), secondary text
    4.5:1, the accent and every signal colour at least 3:1 on the cards, and text on accent buttons 4.5:1."""
    t = theme.palette(key)
    assert contrast(t["TEXT"], t["BG"]) >= 7 and contrast(t["TEXT"], t["PANEL"]) >= 7
    assert contrast(t["MUTED"], t["PANEL"]) >= 4.5 and contrast(t["MUTED"], t["RAISED"]) >= 4.5
    assert contrast(t["FAINT"], t["PANEL"]) >= 2.2
    assert contrast(t["GOLD"], t["PANEL"]) >= 4.5 and contrast(t["GOLD"], t["ACCENT_TINT"]) >= 4.5
    assert contrast(t["ON_ACCENT"], t["GOLD"]) >= 4.5
    for name in STATUS:
        assert contrast(t[name], t["PANEL"]) >= 3, (key, name)
    assert contrast(t["MAP"]["label"], t["MAP"]["land"]) >= 4
    assert contrast(t["MAP"]["place"], t["MAP"]["land"]) >= 7


@pytest.mark.parametrize("key", theme.ORDER)
def test_bands_stay_apart(key):
    """The three Wi-Fi bands, Bluetooth and the Wi-Fi total never share a colour, in any theme."""
    t = theme.palette(key)
    colours = [t["BAND_24"], t["BAND_5"], t["BAND_6"], t["BLE_COLOR"], t["BT_COLOR"], t["TOTAL_COLOR"]]
    assert len({c.lower() for c in colours}) == len(colours)


def test_the_original_look_is_unchanged():
    t = theme.palette("default")
    assert (t["BG"], t["PANEL"], t["RAISED"], t["LINE"], t["TEXT"], t["MUTED"], t["FAINT"]) == (
        "#0b0d12", "#12151c", "#181c25", "#232836", "#e6e8ee", "#8a91a3", "#555c6e")
    assert (t["GOLD"], t["GREEN"], t["AMBER"], t["RED"], t["BLUE"], t["VIOLET"], t["CYAN"]) == (
        "#f5b301", "#2fd27a", "#ffb020", "#ff4d5e", "#4da3ff", "#a77bff", "#33d6e0")
    assert theme.BAND_COLORS == {"2.4": "#2fd27a", "5": "#4da3ff", "6": "#ff5ad1"}
    assert theme.MAP["land"] == "#151a22" and theme.TILE_SHADE == 120
    assert charts.security_color("WPA2") == "#f5b301" and charts.security_color("WEP") == "#ff7a45"
    assert theme.rssi_color(-60) == "#f5b301"


def test_apply_changes_every_colour_and_shared_tables():
    land = theme.MAP
    theme.apply("light")
    assert theme.BG == "#eef0f3" and theme.DARK is False and theme.TILE_SHADE == 0
    assert theme.MAP is land and land["land"] == theme.palette("light")["MAP"]["land"]
    assert theme.BAND_COLORS["2.4"] == theme.GREEN == "#12804a"
    assert charts.security_color("Open") == theme.RED
    assert charts.grade_color({"letter": "C", "color": "#f5b301"}) == theme.YELLOW
    assert theme.rssi_color(-60) == theme.SIG_MID
    assert theme.apply("no such theme") == "default" and theme.BG == "#0b0d12"


def test_using_puts_the_theme_back():
    theme.apply("arctic")
    before = (theme.BG, theme.GOLD, dict(theme.BAND_COLORS), dict(theme.MAP), theme.STYLE)
    with theme.using("default"):
        assert theme.BG == "#0b0d12" and theme.GOLD == "#f5b301"
        assert theme.MAP["land"] == before[3]["land"]       # the map thread is left alone
    assert (theme.BG, theme.GOLD, dict(theme.BAND_COLORS), dict(theme.MAP), theme.STYLE) == before


def test_saved_theme_and_the_override(tmp_path, monkeypatch):
    monkeypatch.delenv("QMDESK_THEME", raising=False)
    prefs = Prefs(tmp_path / "desktop.json")
    assert prefs["theme"] == "default"
    prefs.set("theme", "tactical")
    assert json.loads((tmp_path / "desktop.json").read_text())["theme"] == "tactical"
    assert theme.apply_saved(Prefs(tmp_path / "desktop.json")) == "tactical"
    monkeypatch.setenv("QMDESK_THEME", "night")
    assert theme.apply_saved(prefs) == "night"
    monkeypatch.delenv("QMDESK_THEME")
    prefs.set("theme", "gone")
    assert theme.apply_saved(prefs) == "default"


def test_the_report_keeps_its_own_colours(tmp_path):
    from qmdesk import analysis, report
    log = tmp_path / "drive.wigle.csv"
    log.write_text("WigleWifi-1.4,appRelease=x\nMAC,SSID,AuthMode,FirstSeen,Channel,RSSI,CurrentLatitude,"
                   "CurrentLongitude,AltitudeMeters,AccuracyMeters,Type\n"
                   "aa:bb:cc:dd:ee:01,Cafe,[ESS],2026-11-29 10:00:00,6,-60,40.0,-83.0,200,5,WIFI\n")
    r = analysis.analyze([log], classify=False)
    plain = report.write_report(r, tmp_path / "a").read_text(encoding="utf-8")
    theme.apply("light")
    themed = report.write_report(r, tmp_path / "b").read_text(encoding="utf-8")
    assert theme.BG == theme.palette("light")["BG"]          # back to the app's theme afterwards
    made = re.compile(r"made \d{4}-\d\d-\d\d \d\d:\d\d")
    assert made.sub("", plain) == made.sub("", themed)


def test_settings_picker_saves_and_offers_to_reopen(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    window.open_page("Settings")
    app.processEvents()
    card = window.pages["Settings"].appearance
    assert [t.key for t in card.tiles] == list(theme.ORDER)
    assert card.apply_box.isHidden()
    assert "In use" in card.tiles[0].tag.text()
    card.choose("wdgwars")
    assert ctl.prefs["theme"] == "wdgwars"
    assert not card.apply_box.isHidden() and card.b_apply.text() == "Reopen now"
    assert card.tiles[3].property("chosen") == "true" and card.tiles[0].property("chosen") == "false"
    ctl.start_wardrive()
    card.refresh()
    assert card.b_apply.text() == "Stop scan and reopen"
    ctl.stop_wardrive()
    card.choose("default")                       # "Keep Quartermaster"
    assert card.apply_box.isHidden() and ctl.prefs["theme"] == "default"
    # The tiles flow: four across on a 960 x 600 screen, two on a narrow portrait one (480 x 800), and the card never holds a
    # page open sideways.
    assert 3 <= card.cols <= 4
    from qmdesk.themepicker import AppearanceCard
    loose = AppearanceCard(ctl)
    assert loose.minimumSizeHint().width() <= 540
    loose.resize(376, 900)          # Settings on a 480 x 800 portrait screen
    loose.show()
    app.processEvents()
    assert loose.cols == 2
    for tile in loose.tiles:
        assert tile.geometry().right() <= loose.width()
    loose.resize(900, 600)
    app.processEvents()
    assert loose.cols == 4
    loose.close()
    card.choose("light")
    window.reopen()
    assert window.reopen_args[:3] == ["--no-splash", "--page", "Settings"]
    assert "--windowed" in window.reopen_args and "--geometry" in window.reopen_args


def test_reopen_brings_the_window_back_in_the_theme(tmp_path):
    """The command the app runs to reopen itself starts it on the page it was on, in the saved theme."""
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path), APPDATA=str(tmp_path), QT_QPA_PLATFORM="offscreen",
               QMDESK_THEME="")
    directory = tmp_path / ("Quartermaster Desktop" if os.name == "nt" else "quartermaster-desktop")
    directory.mkdir()
    (directory / "desktop.json").write_text(json.dumps({"theme": "arctic"}), encoding="utf-8")
    code = ("import sys; sys.argv[1:] = []\n"
            "from qmdesk import theme, prefs\n"
            "print(theme.apply_saved(prefs.Prefs()))\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=env, capture_output=True, text=True,
                         timeout=60)
    assert out.stdout.strip().splitlines()[-1] == "arctic", out.stderr
