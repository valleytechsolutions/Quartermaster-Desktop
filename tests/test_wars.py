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
        {"lat": 40.0, "lng": -105.0},                                               # a spot with no size: not a tile
        {"id": 7},
        "nonsense",
    ])
    assert len(tiles) == 7 and unread == 3
    assert tiles[0]["box"] == (40.0, -105.0, 40.01, -104.99) and tiles[0]["team"] == "Crusade"
    assert tiles[0]["strength"] == 0.5
    assert tiles[1]["box"] == tiles[0]["box"]
    assert tiles[2]["team"] == "Owls" and tiles[3]["team"] == "Technocracy"
    s, w, n, e = tiles[3]["box"]
    assert s < n and w < e and -107 < w < -105 and 40 < s < 41 and abs(e - w - 360 / 2 ** 15) < 1e-9
    s, w, n, e = tiles[4]["box"]
    assert abs((n - s) * 111320 - 200) < 1 and tiles[4]["strength"] == 0.75
    assert tiles[5]["ring"][0] == (40.0, -105.0) and tiles[6]["ring"][1] == (40.0, -104.99)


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
        return 200, json.dumps({"ok": True, "me": {"team": "Crusade"},
                                "decay_nearby": [{"bbox": [40, -105, 40.01, -104.99], "team": "Crusade"}]}).encode()
    clock = [1000.0]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=lambda: clock[0])
    assert layer.poll((40.0, -105.0))
    run_until(app, layer)
    assert len(calls) == 2 and len(layer.rabbits) == 1 and len(layer.tiles) == 1 and layer.me["team"] == "Crusade"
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
