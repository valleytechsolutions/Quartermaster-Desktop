"""The Wardrive page on a small screen, its counters, and the app-wide pieces that make 960x600 work."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from quartermaster import config

from qmdesk import units
from qmdesk.core import Controller
from qmdesk.drivesummary import facts
from qmdesk.wardrive import COL, Rate


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def run(app, seconds, window):
    end = time.time() + seconds
    while time.time() < end:
        t = time.time()
        while time.time() - t < 0.3:
            app.processEvents()
            time.sleep(0.02)
        window.ctl.tick()
        window.refresh()


def test_rate_counts_the_last_minute_only():
    now = [0.0]
    rate = Rate(clock=lambda: now[0])
    total = 0
    for second in range(0, 181):
        now[0] = float(second)
        total += 2 if second < 120 else 0       # two a second for two minutes, then nothing
        rate.add(total)
    assert rate.per_minute() == 0
    assert rate.peak == 120
    steps = rate.history()
    assert max(steps) == 60 and steps[-1] == 0 and len(steps) <= 20


def test_rate_never_guesses_from_a_few_seconds():
    now = [0.0]
    rate = Rate(clock=lambda: now[0])
    rate.add(0)
    now[0] = 5.0
    rate.add(300)                               # the first burst of a drive
    assert rate.per_minute() == 300
    assert rate.peak == 0                       # not a whole minute yet


def test_units():
    assert units.distance(1609.344, True) == "1.0 mi"
    assert units.distance(2500) == "2.5 km"
    assert units.speed(10, False) == "36 km/h"
    assert units.speed(10, True) == "22 mph"
    assert units.compass(0) == "N" and units.compass(100) == "E" and units.compass(350) == "N"
    assert units.imperial({"country": "US"}, {"units": "auto"})
    assert not units.imperial({"country": "DE"}, {"units": "auto"})
    assert units.imperial({"country": "DE"}, {"units": "imperial"})


def test_summary_facts():
    st = {"wifi": 200, "ble": 40, "bands": {"2.4": 120, "5": 60, "6": 20}, "security": {"OPEN": 18, "WEP": 2},
          "elapsed": 1800, "rows": 900, "sightings": 5000, "watch": {"alerts": 3}}
    found = {name: (value, detail) for name, value, _c, detail in facts(st, 12000, 55)}
    assert found["Wi-Fi networks"][0] == "200"
    assert found["Open Wi-Fi"] == ("20", "10% of Wi-Fi")
    assert found["Distance"] == ("12.0 km", "average 24 km/h")
    assert found["Time"][1] == "400 networks an hour"
    assert found["Best minute"][0] == "55"


def test_small_screen_side_bar_and_list(app, tmp_path):
    from qmdesk.window import MainWindow, SIDE_RAIL, SIDE_WIDE
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    run(app, 0.5, window)
    assert window.side.width() == SIDE_RAIL
    assert window.navs["Wardrive"].text() == "◉" and window.navs["Wardrive"].toolTip() == "Wardrive"
    window.toggle_sidebar()
    assert window.side.width() == SIDE_WIDE and ctl.prefs["sidebar"] == "wide"
    window.toggle_sidebar()
    assert window.side.width() == SIDE_RAIL

    page = window.pages["Wardrive"]
    page.toggle()
    try:
        run(app, 4, window)
        assert page.model.rowCount() > 0
        table = page.table
        shown = [c for c in range(page.model.columnCount()) if not table.isColumnHidden(c)]
        assert COL["Name"] in shown and COL["Signal"] in shown
        widths = sum(table.columnWidth(c) for c in shown)
        assert widths <= table.viewport().width() + 2        # never a sideways scroll
        # The user's own choice of columns wins and is kept.
        page._column_shown("Address", False)
        assert table.isColumnHidden(COL["Address"]) and "Address" in ctl.prefs["live_hidden"]
        page._column_shown("Address", True)
        # Open only keeps open and WEP Wi-Fi.
        page.b_open.click()
        for r in range(page.proxy.rowCount()):
            row = page.model.rows[page.proxy.mapToSource(page.proxy.index(r, 0)).row()]
            assert row["kind"] == "WIFI" and row["security"] in ("OPEN", "WEP")
        page.b_open.click()
        # The big map hides the counters and the list, and comes back.
        page.b_focus.click()
        assert not page.live_box.isVisible() and not page.stats_box.isVisible()
        page.b_focus.click()
        assert page.live_box.isVisible()
        assert page.s_wifi.total.text() != "0"
    finally:
        page.toggle()
    run(app, 1.2, window)
    assert window.summary is not None and window.summary.values["Wi-Fi networks"] != "0"
    window.summary.close()
    # Turned off, no summary next time.
    ctl.prefs["drive_summary"] = False
    window.summary = None
    page.toggle()
    run(app, 1.2, window)
    page.toggle()
    run(app, 1.2, window)
    assert window.summary is None
    window.close()


def test_long_titles_end_in_dots(app):
    from qmdesk.widgets import StatCard
    card = StatCard("A very long title for a small card")
    card.resize(90, 80)
    card.show()
    app.processEvents()
    assert card.title.text() == "A VERY LONG TITLE FOR A SMALL CARD"
    assert QLabel.text(card.title).endswith("…")
    assert card.title.toolTip() == "A VERY LONG TITLE FOR A SMALL CARD"
    card.close()


def test_discard_stops_without_saving(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    page = window.pages["Wardrive"]
    page.toggle()
    run(app, 3, window)
    assert page.b_discard.isVisible()
    logs = ctl.status().get("log")
    assert logs
    page.discard(ask=False)
    run(app, 1.2, window)
    assert not ctl.wardriving and not page.b_discard.isVisible()
    assert window.summary is None and ctl.last_summary is None
    assert not os.path.exists(logs)
    assert not [f for f in ctl.log_files() if f["kind"] == "Wi-Fi + BT"]
    window.close()


def test_api_keys_live_in_settings(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    assert "Uploads" not in window.pages
    window.open_api_keys()
    run(app, 0.5, window)
    settings = window.pages["Settings"]
    assert window.stack.currentWidget() is settings
    assert settings.keys.fields and settings.keys.visibleRegion().isEmpty() is False
    window.close()


def test_empty_tables_say_what_to_do(app):
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QTableView
    from qmdesk.widgets import EmptyHint
    model = QStandardItemModel(0, 2)
    view = QTableView()
    view.setModel(model)
    view.resize(400, 200)
    view.show()
    hint = EmptyHint(view, "Nothing yet. Press Listen.")
    app.processEvents()
    assert hint.isVisible() and hint.text() == "Nothing yet. Press Listen."
    model.appendRow([QStandardItem("a"), QStandardItem("b")])
    app.processEvents()
    assert not hint.isVisible()
    model.removeRows(0, 1)
    app.processEvents()
    assert hint.isVisible()
    view.close()


def test_about_page_has_the_basics(app, tmp_path):
    from qmdesk import __version__
    from qmdesk.pages import system_text
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    text = system_text(ctl, plain=True)
    assert __version__ in text and "Python" in text and "Qt" in text
