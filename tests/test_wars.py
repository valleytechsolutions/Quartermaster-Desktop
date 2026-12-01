"""The WDGWars layer: reading the site's answers, asking politely, keeping them on disk, and drawing them."""

import json
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import enginefit, wars
from qmdesk.core import Controller

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def settle(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def test_every_tile_shape_it_knows_and_none_it_does_not():
    tiles, unread = wars.read_tiles([
        {"bbox": [40.0, -105.0, 40.01, -104.99], "team": "Crusade", "hp": 50},
        {"bbox": [-105.0, 40.0, -104.99, 40.01]},                                   # GeoJSON order
        {"south": 40.0, "west": -105.0, "north": 40.01, "east": -104.99, "gang": {"name": "Owls"}},
        {"tile": "15/6719/12385", "faction": 3},
        {"lat": 40.0, "lng": -105.0, "size_m": 200, "decay": 0.25},
        {"geometry": {"type": "Polygon", "coordinates": [[[-105.0, 40.0], [-104.99, 40.0], [-104.99, 40.01]]]}},
        {"polygon": [[40.0, -105.0], [40.0, -104.99], [40.01, -104.99]]},
        {"lat": 40.0, "lng": -105.0, "critical": True},                             # a corner: the portal's grid cell
        {"id": 7},
        "nonsense",
    ])
    assert len(tiles) == 8 and unread == 2
    assert tiles[7]["box"] == (40.0, -105.0, 40.0 + wars.GRID, -105.0 + wars.GRID) and tiles[7]["state"] == "critical"
    assert tiles[0]["box"] == (40.0, -105.0, 40.01, -104.99) and tiles[0]["team"] == "Crusade"
    assert tiles[0]["strength"] == 0.5
    assert tiles[1]["box"] == tiles[0]["box"]
    assert tiles[2]["team"] == "Owls" and tiles[3]["team"] == "Technocracy"
    s, w, n, e = tiles[3]["box"]
    assert s < n and w < e and -107 < w < -105 and 40 < s < 41 and abs(e - w - 360 / 2 ** 15) < 1e-9
    s, w, n, e = tiles[4]["box"]
    assert abs((n - s) * 111320 - 200) < 1 and tiles[4]["strength"] == 0.75
    assert tiles[5]["ring"][0] == (40.0, -105.0) and tiles[6]["ring"][1] == (40.0, -104.99)


# The answer the portal's own map gets (late 2026), cut down: compact cells name their team by id.
MEMBER = {"ok": True, "grid_lat": 0.02, "grid_lng": 0.02, "grid_through": "2026-12-01T18:34:02Z",
          "gangs": {"1": {"name": "Watch Dogs OG's", "color": "#00e5ff", "members": 33},
                    "20": {"name": "Black Wire Militia", "color": "#f04242", "members": 4}},
          "cells": [{"lat": 49.92, "lng": 19.92, "count": 98, "users": 1, "user_id": 0, "relay": 0, "towers": 0,
                     "gang_id": 1},
                    {"lat": 49.94, "lng": 19.92, "count": 7, "users": 2, "user_id": 0, "towers": 3, "gang_id": 20},
                    {"lat": 49.94, "lng": 19.94, "count": 5, "gang_id": 77},
                    {"lat": "x", "lng": 1}],
          "solo_cells": [[49.96, 19.92]],
          "gang_hulls": [{"gang_id": 20, "hull": [[49.9, 19.9], [49.9, 19.96], [49.96, 19.96]]}],
          "bbox": [49.9, 19.8, 50.2, 20.2], "compact": True, "zoom": 12}


def test_who_holds_which_cell():
    tiles, unread = wars.read_territory(MEMBER)
    assert unread == 1
    cells = [t for t in tiles if t["box"]]
    og, bw, unknown, solo = cells
    assert og["team"] == "Watch Dogs OG's" and og["color"] == "#00e5ff" and og["aps"] == 98
    s, w, n, e = og["box"]
    assert (s, w) == (49.92, 19.92) and abs(n - 49.94) < 1e-9 and abs(e - 19.94) < 1e-9   # SW corner + grid
    assert bw["team"] == "Black Wire Militia" and bw["users"] == 2 and bw["towers"] == 3
    assert unknown["team"] == "Team #77" and solo["team"] == wars.SOLO
    hull = [t for t in tiles if t["ring"]]
    assert len(hull) == 1 and hull[0]["team"] == "Black Wire Militia" and hull[0]["color"] == "#f04242"
    # The team outlines (/api/territories) read too.
    outlines, _ = wars.read_territory([{"name": "LAB5", "color": "#a855f7", "hull": [[1, 2], [1, 3], [2, 3]]}])
    assert outlines[0]["team"] == "LAB5" and outlines[0]["color"] == "#a855f7" and outlines[0]["ring"][0] == (1, 2)


def test_asks_for_the_map_area_as_the_portal_does():
    seen = []

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        seen.append(url)
        return 200, json.dumps(MEMBER).encode()
    status, found, answer_shape = wars.fetch_territories("k" * 64, (49.9, 19.8, 50.2, 20.2), ask, zoom=12.6)
    assert status == 200 and len(found["tiles"]) == 5 and "cells" in answer_shape
    assert seen == ["https://wdgwars.pl/api/member-territories?compact=1&slim=1&zoom=12"
                    "&bbox=19.8000,49.9000,20.2000,50.2000"]                        # west, south, east, north
    assert wars.area((49.913, 19.811, 49.987, 19.889)) == (49.9, 19.8, 50.0, 19.9)  # whole cells


def test_tapped_cell_and_the_key():
    layer = wars.Wars.__new__(wars.Wars)
    layer.territory, _ = wars.read_territory(MEMBER)
    layer.territory = [t for t in layer.territory if t["box"]]
    layer.tiles, _ = wars.read_tiles([{"lat": 49.92, "lng": 19.92, "vulnerable": True}], "Watch Dogs OG's")
    layer.me = {"team": "Watch Dogs OG's"}
    cell = layer.tile_at(49.93, 19.93)
    assert cell["team"] == "Watch Dogs OG's" and cell["state"] == "vulnerable" and cell["aps"] == 98
    words = wars.detail(cell, "Watch Dogs OG's")
    assert "your team" in words and "98 networks" in words and "Vulnerable" in words
    assert "3 relay towers" in wars.detail(layer.tile_at(49.95, 19.93))
    assert layer.tile_at(10, 10) is None
    key = layer.legend((49.9, 19.9, 50.0, 20.0))
    assert key[0][0] == "Watch Dogs OG's" and key[0][1] == "#00e5ff"            # your own team first
    assert {team for team, _c, _n in key} == {"Watch Dogs OG's", "Black Wire Militia", "Team #77", wars.SOLO}


def test_game_state_and_targets():
    state = wars.read_state({"ok": True, "me": {"username": "kal", "level": 9, "team": "Arcanum"},
                             "uconsole_rank": {"position": 3, "of": 50},
                             "decay_nearby": [{"bbox": [1, 2, 1.1, 2.1]}]})
    assert state["team"] == "Arcanum" and state["rank"] == 3 and state["tiles_known"] and len(state["tiles"]) == 1
    # null means the site has not worked it out yet: the tiles already shown stay.
    assert not wars.read_state({"ok": True, "decay_nearby": None})["tiles_known"]
    rabbits = wars.read_rabbits([{"lat": 40.1, "lng": -105.1, "name": "Hop"}, {"lat": 0, "lng": 0},
                                 {"lat": "x"}, {"lat": 95, "lng": 1}])
    assert rabbits == [{"lat": 40.1, "lon": -105.1, "name": "Hop"}]


def test_asks_politely_with_its_own_name():
    seen = []

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        seen.append((url, headers, agent))
        return 200, json.dumps({"ok": True, "rabbits": []}).encode()
    wars.fetch_state("k" * 64, 40.123456, -105.987654, ask)
    wars.fetch_rabbits("k" * 64, ask)
    url, headers, agent = seen[0]
    assert url == "https://wdgwars.pl/api/game-state?lat=40.12&lng=-105.99"     # about a kilometre, no closer
    assert headers == {"X-API-Key": "k" * 64}
    assert agent.startswith("QuartermasterDesktop/") and "WatchDogsGo" not in agent and "Python/" in agent
    assert seen[1][0] == "https://wdgwars.pl/api/rabbits"


def run_until(app, layer, seconds=2.0):
    end = time.time() + seconds
    while layer._busy and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    assert not layer._busy


def test_layer_asks_when_due_backs_off_and_remembers(app, tmp_path):
    calls = []
    reply = {"status": 200}

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        calls.append(url)
        if reply["status"] != 200:
            return reply["status"], b"{}"
        if "rabbits" in url:
            return 200, json.dumps({"ok": True, "rabbits": [{"lat": 40, "lng": -105}]}).encode()
        if "member-territories" in url:
            return 200, json.dumps(MEMBER).encode()
        return 200, json.dumps({"ok": True, "me": {"team": "Crusade"},
                                "decay_nearby": [{"bbox": [40, -105, 40.01, -104.99], "team": "Crusade"}]}).encode()
    clock = [1000.0]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=lambda: clock[0])
    assert layer.poll((40.0, -105.0))
    run_until(app, layer)
    assert len(calls) == 3 and len(layer.rabbits) == 1 and len(layer.tiles) == 1 and layer.me["team"] == "Crusade"
    assert len(layer.territory) == 5                         # and every team's cells around that place
    assert layer.tiles[0]["state"] == "decaying"            # the game state only ever lists your ground wearing off
    assert not layer.poll((40.0, -105.0))                      # not due yet
    clock[0] += wars.STATE_EVERY
    assert layer.poll((40.0, -105.0))
    run_until(app, layer)
    assert calls[-1].startswith("https://wdgwars.pl/api/game-state")
    # Asked to wait: it waits a long while, and keeps what it had.
    reply["status"] = 429
    clock[0] += wars.RABBITS_EVERY
    layer.poll((40.0, -105.0))
    run_until(app, layer)
    assert layer.note == "busy" and len(layer.tiles) == 1
    count = len(calls)
    clock[0] += wars.RABBITS_EVERY
    assert not layer.poll((40.0, -105.0)) and len(calls) == count
    # The next start shows the last answer at once, before asking anything.
    again = wars.Wars(tmp_path, accounts=lambda: {}, ask=ask)
    assert len(again.tiles) == 1 and len(again.rabbits) == 1 and again.me["team"] == "Crusade"
    assert "game_state_shape" in json.loads((tmp_path / "wdgwars" / "map.json").read_text())
    # No key: it says so and asks nothing.
    assert not again.poll((40.0, -105.0)) and "API key" in again.words()


def test_wars_on_the_wardrive_and_plan_maps(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        page = w.pages["Wardrive"]
        assert not page.map.show_wars and not page.b_wars.isChecked()
        page.b_wars.click()
        assert ctl.prefs["wars_layer"] is True and page.map.show_wars
        run_until(app, page.wars, 3)
        settle(app, 0.3)
        assert page.wars.tiles and page.wars.rabbits and "Technocracy" in page.b_wars.toolTip()
        page.map.grab()                                         # draws the territory and the targets
        w.open_page("Plan")
        plan = w.pages["Plan"]
        plan.refresh()
        assert plan.map.show_wars and plan.b_wars.isChecked() and plan.wars is page.wars
        assert plan.wars_note.isVisibleTo(plan) and "target" in plan.wars_note.text()
        plan.map.grab()
        plan.b_wars.click()
        assert ctl.prefs["wars_layer"] is False
        w.open_page("Wardrive")
        page.refresh()
        assert not page.map.show_wars and not page.b_wars.isChecked()
    finally:
        w.close()
        ctl.close()


def test_territory_follows_the_map(app, tmp_path):
    calls = []
    reply = {"status": 200}

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        calls.append(url)
        if "member-territories" in url:
            return reply["status"], json.dumps(MEMBER if reply["status"] == 200 else {"ok": False}).encode()
        return 200, json.dumps({"ok": True, "rabbits": [], "me": {"team": "x"}, "decay_nearby": []}).encode()
    clock = [1000.0]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=lambda: clock[0])
    view = (49.9, 19.85, 49.98, 19.99)
    assert layer.poll((49.94, 19.92), view, 13)
    run_until(app, layer)
    assert any("member-territories" in c for c in calls) and len(layer.territory) == 5
    assert wars.covers(layer.territory_area, wars.area(view))
    assert "5 cells held by" in layer.words()
    # A small pan stays inside what was asked: nothing new. Far away: asked again a few seconds later.
    clock[0] += 5
    assert not layer.poll((49.94, 19.92), (49.91, 19.86, 49.99, 20.0), 13)
    count = len(calls)
    assert layer.poll((52.2, 21.0), (52.1, 20.9, 52.3, 21.1), 13)
    run_until(app, layer)
    assert len(calls) > count and "bbox=20.9" in calls[-1] or any("bbox=20.8" in c for c in calls[count:])
    # A server with no such route: said once, never asked again, and the rest keeps working.
    reply["status"] = 404
    clock[0] += wars.TERRITORY_EVERY
    layer.poll((52.2, 21.0), (52.1, 20.9, 52.3, 21.1), 13)
    run_until(app, layer)
    assert layer.territory_note == "no route" and "no territory feed" in layer.words()
    count = len(calls)
    clock[0] += wars.TERRITORY_EVERY
    layer.poll((52.2, 21.0), (52.1, 20.9, 52.3, 21.1), 13)
    run_until(app, layer)
    assert not any("member-territories" in c for c in calls[count:])
    # The cells come back at the next start, before anything is asked.
    again = wars.Wars(tmp_path, accounts=lambda: {}, ask=ask)
    assert len(again.territory) == len(layer.territory) and again.territory_area == layer.territory_area


def test_pins_scale_and_ground_on_the_wardrive_map(app, tmp_path):
    from qmdesk import pins, tilemap
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs.set("wars_layer", True)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        page = w.pages["Wardrive"]
        settle(app, 0.5)
        page.drop_pin()
        assert len(page.pins.items) == 1 and page.map.pins[0] is page.pins.items[0]
        pin = page.pins.items[0]
        page.map._clicked(pin["lat"], pin["lon"])
        assert page.map.selected == ("pin", pin["when"]) and "remove" in page.pick_note.text()
        page.pick_note.mousePressEvent(None)                    # tapping the note removes the pin
        assert page.pins.items == [] and json.loads((tmp_path / pins.FILE).read_text()) == []
        page.drop_pin()
        assert len(pins.Pins(tmp_path).items) == 1               # kept on disk
        # A finger on the note: the note lies over the map, and the map must not take it as a tap of its own
        # (that closed the note and kept the pin, in 0.2.31).
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        pin = page.pins.items[0]
        page.map.follow(False)                                  # the demo drive moves on: hold the map still
        page.map.center = (pin["lat"], pin["lon"])
        page.map.update()
        settle(app, 0.1)
        spot = page.map.to_screen(pin["lat"], pin["lon"])
        finger = QTest.createTouchDevice()
        for widget, at in ((page.map, QPoint(int(spot.x()), int(spot.y()) - 12)), (page.pick_note, None)):
            at = widget.mapTo(w, at if at is not None else widget.rect().center())
            QTest.touchEvent(w, finger).press(0, at)
            settle(app, 0.05)
            QTest.touchEvent(w, finger).release(0, at)
            settle(app, 0.4)
            if widget is page.map:
                assert page.map.selected == ("pin", pin["when"]) and page.pick_note.isVisible()
        assert page.pins.items == [] and not page.pick_note.isVisible()
        page.drop_pin()
        # The scale bar: a round distance, in the road's units.
        page.map.miles = False
        px, words = page.map.scale()
        assert 20 < px <= 96 and (words.endswith(" m") or words.endswith(" km"))
        page.map.miles = True
        assert page.map.scale()[1].endswith(("ft", "mi"))
        tilemap.MILES = False
        # Driving onto another team's ground says so, once.
        run_until(app, page.wars, 3)
        settle(app, 0.3)
        seen = []
        w.toast = lambda text, color=None, seconds=3.5: seen.append(text)
        rival = next(t for t in page.wars.territory if t["team"] != page.wars.me.get("team"))
        s, w_, n, e = rival["box"]
        page._ground = ""
        page._ground_note({"valid": True, "latitude": (s + n) / 2, "longitude": (w_ + e) / 2})
        page._ground_note({"valid": True, "latitude": (s + n) / 2, "longitude": (w_ + e) / 2})
        assert len(seen) == 1 and seen[0].startswith("Entering %s ground" % rival["team"])
        ctl.prefs.set("wars_ground_alerts", False)
        page._ground_note({"valid": True, "latitude": 0.5, "longitude": 0.5})
        assert page._ground is None and len(seen) == 1
    finally:
        w.close()
        ctl.close()


def test_territory_is_kept_for_no_internet(app, tmp_path):
    """Every area seen stays: a new answer replaces only the cells of the area it covers, and all of it is on disk."""
    online = {"up": True}

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        if not online["up"]:
            raise OSError("no internet")
        if "member-territories" in url:
            w, s, e, n = (float(v) for v in url.split("bbox=")[1].split(","))
            cells = [{"lat": round(s + 0.02, 2), "lng": round(w + 0.02, 2), "count": 4, "gang_id": 1}]
            return 200, json.dumps(dict(MEMBER, cells=cells, solo_cells=[], gang_hulls=[])).encode()
        return 200, json.dumps({"ok": True, "rabbits": [], "decay_nearby": []}).encode()
    clock = [1000.0]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=lambda: clock[0])
    layer.poll((49.94, 19.92), (49.9, 19.9, 49.98, 19.98), 13)
    run_until(app, layer)
    clock[0] += 5
    layer.poll((52.2, 21.0), (52.1, 20.9, 52.3, 21.1), 13)
    run_until(app, layer)
    assert len(layer.territory) == 2                              # Krakow and Warsaw both kept
    assert (tmp_path / "wdgwars" / wars.CELLS).exists()
    # An offline map region asks for its own territory too.
    assert layer.fetch_region((40.0, -105.3, 40.1, -105.2))
    run_until(app, layer)
    assert len(layer.territory) == 3
    # No internet: nothing lost, and the next start has it all.
    online["up"] = False
    clock[0] += wars.TERRITORY_EVERY
    layer.poll((52.2, 21.0), (52.1, 20.9, 52.3, 21.1), 13)
    run_until(app, layer)
    assert layer.note == "offline" and len(layer.territory) == 3
    again = wars.Wars(tmp_path, accounts=lambda: {}, ask=ask, clock=lambda: clock[0] + 3600)
    warsaw = next(t for t in again.territory if t["box"][0] > 52)
    s, w, n, e = warsaw["box"]
    assert len(again.territory) == 3 and again.tile_at((s + n) / 2, (w + e) / 2)["team"] == "Watch Dogs OG's"
    assert "territory as of" in again.words()
