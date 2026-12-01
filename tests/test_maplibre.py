"""The optional MapLibre engine: its style, the local server that feeds it (offline files first, the shared online
cache next, fonts kept on disk), the Settings row that installs and turns it on, and the map drawing over it."""

import gzip
import json
import os
import time
import urllib.request

import pytest
from PySide6.QtWidgets import QApplication

from mapfixture import make_town
from qmdesk import maplibre, offline, onlinemap, theme


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_style_has_both_layouts_in_the_theme_colours():
    st = maplibre.style("http://127.0.0.1:1/tok/", local_maxzoom=15)
    assert st["version"] == 8 and st["glyphs"].startswith("http://127.0.0.1:1/tok/fonts/")
    assert st["sources"]["online"]["maxzoom"] == onlinemap.MAXZOOM and st["sources"]["local"]["maxzoom"] == 15
    ids = [layer["id"] for layer in st["layers"]]
    assert len(ids) == len(set(ids))
    # Offline files are drawn over what came from the internet, and both vector layouts are styled.
    assert ids.index("local-earth") > ids.index("online-label-place")
    layers = {layer["id"]: layer for layer in st["layers"]}
    for name in ("roads-highway", "transportation-highway", "buildings", "building", "label-places",
                 "label-place", "water"):
        assert "online-" + name in layers and "local-" + name in layers
    assert layers["background"]["paint"]["background-color"] == theme.MAP["land"]
    assert layers["local-water"]["paint"]["fill-color"] == theme.MAP["water"]
    assert layers["online-transportation-major"]["paint"]["line-color"] == theme.MAP["major"]
    # Line widths follow the built-in engine's (its zoom is MapLibre's plus one).
    width = layers["online-roads-highway"]["paint"]["line-width"]
    stops = dict(zip(width[3::2], width[4::2]))
    assert stops[13] == pytest.approx(3.2)


def test_server_serves_offline_files_first_then_the_online_cache(tmp_path):
    lat, lon = 39.96, -83.0
    (tmp_path / "maps").mkdir()
    make_town(str(tmp_path / "maps" / "town.pmtiles"), (lon - 0.02, lat - 0.015, lon + 0.02, lat + 0.015), 14)
    asked = []

    def fetch(url, timeout=12):
        asked.append(url)
        if url == onlinemap.TILEJSON:
            return json.dumps({"tiles": ["https://tiles.openfreemap.org/planet/9/{z}/{x}/{y}.pbf"]}).encode()
        if "/fonts/" in url:
            return b"glyphs"
        return gzip.compress(b"online tile")
    online = onlinemap.OnlineVector(tmp_path / "vector", fetch=fetch)
    mode = {"now": "auto"}
    srv = maplibre.Server(library=offline.Library(tmp_path / "maps"), online=online, fetch=fetch,
                          fonts=tmp_path / "fonts", mode=lambda: mode["now"]).start()
    try:
        base = srv.base()
        assert base.startswith("http://127.0.0.1:") and srv.token in base

        def get(path):
            try:
                with urllib.request.urlopen(base + path, timeout=5) as reply:
                    return reply.status, reply.read()
            except urllib.error.HTTPError as exc:
                return exc.code, b""
        status, page = get("page.html")
        assert status == 200 and b"maplibre-gl.js" in page
        assert get("maplibre-gl.js")[0] == 200
        status, body = get("style.json")
        assert status == 200 and json.loads(body)["sources"]["local"]["maxzoom"] == 14 and srv.style_zoom == 14
        # The made-up town is in the offline file: served from it, decompressed.
        n = 1 << 14
        x = int((lon + 180) / 360 * n)
        import math
        y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
        status, tile = get("p/14/%d/%d.pbf" % (x, y))
        assert status == 200 and tile and tile[:2] != b"\x1f\x8b"
        assert get("p/14/1/1.pbf") == (200, b"")                       # not in a file: empty, online shows
        # Online: fetched once, kept on disk, the same cache the built-in engine draws from.
        assert get("o/14/3000/6000.pbf") == (200, b"online tile")
        assert (tmp_path / "vector" / "14" / "3000" / "6000.pbf").exists()
        count = len(asked)
        assert get("o/14/3000/6000.pbf") == (200, b"online tile") and len(asked) == count
        # Offline only: nothing from the internet. Online only: no offline files.
        mode["now"] = "offline"
        assert get("o/14/3001/6000.pbf") == (200, b"") and len(asked) == count
        mode["now"] = "online"
        assert get("p/14/%d/%d.pbf" % (x, y)) == (200, b"")
        mode["now"] = "auto"
        # Fonts: fetched once, then from the disk.
        assert get("fonts/Noto%20Sans%20Regular/0-255.pbf") == (200, b"glyphs")
        assert (tmp_path / "fonts" / "Noto Sans Regular" / "0-255.pbf").exists()
        assert get("fonts/..%2F..%2Fetc/0-255.pbf")[0] == 404
        assert get("fonts/Noto%20Sans%20Regular/x.pbf")[0] == 404
        # Another path, or none: nothing.
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base.replace(srv.token, "nope") + "page.html", timeout=5)
    finally:
        srv.stop()


def test_an_online_tile_that_cannot_be_had_is_not_asked_again_at_once(tmp_path):
    clock = [1000.0]
    calls = []

    def fetch(url, timeout=12):
        calls.append(url)
        raise OSError("no internet")
    online = onlinemap.OnlineVector(tmp_path, fetch=fetch, clock=lambda: clock[0])
    srv = maplibre.Server(library=offline.Library(tmp_path / "none"), online=online, mode=lambda: "auto")
    assert srv.answer("/%s/o/12/1/1.pbf" % srv.token)[0] == 503 and srv.failed == 1
    count = len(calls)
    assert srv.answer("/%s/o/12/1/1.pbf" % srv.token)[0] == 503 and len(calls) == count
    clock[0] += onlinemap.RETRY_S + 1
    srv.answer("/%s/o/12/1/1.pbf" % srv.token)
    assert len(calls) > count


def test_off_unless_chosen_and_installed(monkeypatch):
    assert maplibre.prepare({"map_engine": "builtin"}) == "builtin" and not maplibre.wanted()
    # The tests run with QMDESK_OFFLINE=1: never a web engine there.
    assert maplibre.prepare({"map_engine": "maplibre"}) == "builtin"
    monkeypatch.delenv("QMDESK_OFFLINE")
    monkeypatch.setattr(maplibre, "available", lambda: False)
    assert maplibre.prepare({"map_engine": "maplibre"}) == "builtin"
    argv, words = maplibre.install_command()
    assert (argv is not None and any(a.startswith("PySide6-Addons==") for a in argv)) or "apt" in words


def test_settings_row_installs_then_offers_a_restart(app, tmp_path, monkeypatch):
    from quartermaster import config
    from qmdesk.core import Controller
    from qmdesk.mapsettings import MapsCard
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    installed = {"yes": False}
    monkeypatch.setattr(maplibre, "available", lambda: installed["yes"])
    card = MapsCard(ctl)
    card.show()
    assert card.engine.values[card.engine.currentIndex()] == "builtin" and not card.b_install.isVisibleTo(card)
    card.engine.setCurrentIndex(card.engine.values.index("maplibre"))
    assert ctl.prefs["map_engine"] == "builtin"                 # not before it is there
    assert card.b_install.isVisibleTo(card) and "150 MB" in card.engine_note.text()
    # The install: a pip run of PySide6-Addons, here a stand-in that succeeds.
    import sys
    monkeypatch.setattr(maplibre, "install_command", lambda: ([sys.executable, "-c", "print('ok')"], None))

    card._install()
    assert not card.b_install.isVisibleTo(card) and "Installing" in card.engine_note.text()
    installed["yes"] = True
    end = time.time() + 10
    while card._installer is not None and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    assert card._installer is None
    assert ctl.prefs["map_engine"] == "maplibre" and card.b_restart.isVisibleTo(card)
    assert "Restart" in card.engine_note.text()
    # Back to the built-in engine: saved at once, no restart needed when it is the one running.
    card.engine.setCurrentIndex(card.engine.values.index("builtin"))
    assert ctl.prefs["map_engine"] == "builtin" and not card.b_restart.isVisibleTo(card)
    # A distribution's own Qt: the words to install it by hand.
    monkeypatch.setattr(maplibre, "install_command", lambda: (None, "sudo apt install python3-pyside6.x"))
    installed["yes"] = False
    card.engine.setCurrentIndex(card.engine.values.index("maplibre"))
    card._install()
    assert "sudo apt install" in card.engine_note.text()
    card.close()


def test_the_map_draws_its_layers_over_maplibre(app):
    from qmdesk.tilemap import TileMap

    class Base:
        ready = True
        credit = maplibre.CREDIT
        synced = 0

        def sync(self):
            Base.synced += 1
    m = TileMap(online=False)
    m.resize(300, 200)
    m.base = Base()
    m.position = (39.96, -83.0, None)
    asked = []
    m._tile = lambda z, x, y: asked.append((z, x, y))
    m.grab()
    assert Base.synced == 1 and asked == []                     # no tiles of its own
    assert "MapLibre" in m._credit and m._vector_shown
    m.base = None
    m.grab()
    assert asked                                                # the built-in engine draws again
