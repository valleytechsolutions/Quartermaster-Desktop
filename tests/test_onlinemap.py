"""The online map: OpenFreeMap's vector tiles, fetched in the background, drawn by our renderer, kept on disk."""

import gzip
import json
import time

import pytest
from PySide6.QtWidgets import QApplication

from mapfixture import layer
from qmdesk import onlinemap
from qmdesk.vector import TileRenderer


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def omt_tile():
    """An OpenMapTiles tile, as OpenFreeMap serves them: transportation with class, water, building, place."""
    data = layer("transportation", [(2, {"class": "primary", "name": "Main"}, [[(0, 2048), (4096, 2048)]]),
                                    (2, {"class": "residential"}, [[(2048, 0), (2048, 4096)]])])
    data += layer("water", [(3, {"class": "lake"}, [[(2600, 2600), (3600, 2600), (3600, 3600), (2600, 3600)]])])
    data += layer("building", [(3, {}, [[(100, 100), (400, 100), (400, 400), (100, 400)]])])
    data += layer("place", [(1, {"class": "town", "name": "Testville"}, [[(1800, 1800)]])])
    return gzip.compress(data)


def wait(app, until, seconds=4.0):
    end = time.time() + seconds
    while not until() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return until()


def test_fetched_once_drawn_and_kept(app, tmp_path):
    asked = []
    up = {"net": True}

    def fetch(url, timeout=12):
        asked.append(url)
        if not up["net"]:
            raise OSError("no internet")
        if url == onlinemap.TILEJSON:
            return json.dumps({"tiles": ["https://tiles.openfreemap.org/planet/9/{z}/{x}/{y}.pbf"]}).encode()
        return omt_tile()
    online = onlinemap.OnlineVector(tmp_path, fetch=fetch)
    render = TileRenderer(onlinemap.OnlineLibrary(online))
    online.ready = render.ready.emit
    assert render.get(14, 3000, 6000) is None                  # not here yet: asked in the background
    assert wait(app, lambda: render.get(14, 3000, 6000) not in (None, False))
    image = render.get(14, 3000, 6000)
    assert image.text("vector") == "1" and image.text("credit") == onlinemap.CREDIT
    assert asked[0] == onlinemap.TILEJSON and asked[1] == "https://tiles.openfreemap.org/planet/9/14/3000/6000.pbf"
    assert (tmp_path / "14" / "3000" / "6000.pbf").exists()
    # Past the last level (14) the level-14 tile is drawn bigger: nothing more is fetched.
    count = len(asked)
    assert wait(app, lambda: render.get(16, 12000, 24000) not in (None, False))
    assert len(asked) == count
    # No internet: what was seen is still there, on a fresh start too; a new place is given up on for a while
    # (False), so the raster tiles seen before can stand in.
    up["net"] = False
    again = onlinemap.OnlineVector(tmp_path, fetch=fetch)
    render2 = TileRenderer(onlinemap.OnlineLibrary(again))
    again.ready = render2.ready.emit
    assert wait(app, lambda: render2.get(14, 3000, 6000) not in (None, False))
    render2.get(14, 1, 1)
    assert wait(app, lambda: again.failures >= 1)
    assert render2.get(14, 1, 1) is False
    # The tile address was remembered for the day: no new TileJSON question while it is fresh.
    assert json.loads((tmp_path / "tilejson.json").read_text())["url"].endswith("{y}.pbf")


def test_trim_keeps_the_newest(tmp_path):
    online = onlinemap.OnlineVector(tmp_path, fetch=lambda url, timeout=12: b"")
    for i in range(5):
        path = tmp_path / "14" / "1" / ("%d.pbf" % i)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 1000)
        import os
        os.utime(path, (1000 + i, 1000 + i))
    assert online.trim(keep=2500) == 3
    assert sorted(p.name for p in (tmp_path / "14" / "1").iterdir()) == ["3.pbf", "4.pbf"]


def test_an_old_address_is_replaced_once_there_is_internet(tmp_path):
    """Started with no internet, the app knows only an address of an old build. It must not keep it all day."""
    now, up, asked = [1000.0], {"net": False}, []

    class Gone(OSError):
        code = 404

    def fetch(url, timeout=12):
        asked.append(url)
        if not up["net"]:
            raise OSError("no internet")
        if url == onlinemap.TILEJSON:
            return json.dumps({"tiles": ["https://tiles.openfreemap.org/planet/%s/{z}/{x}/{y}.pbf" % up["build"]]}
                              ).encode()
        if "/%s/" % up["build"] not in url:
            raise Gone("taken down")
        return omt_tile()
    online = onlinemap.OnlineVector(tmp_path, fetch=fetch, clock=lambda: now[0])
    assert online.fetch_now(10, 1, 1) is None
    up.update(net=True, build="new")
    now[0] += onlinemap.ADDRESS_S + 1
    assert online.fetch_now(10, 1, 1) is not None and "/new/" in asked[-1]
    # Left running, the build is taken down: the current one is asked for without waiting for tomorrow.
    up["build"] = "newer"
    now[0] += 3600
    assert online.fetch_now(10, 2, 2) is None
    now[0] += onlinemap.RETRY_S + 1
    assert online.fetch_now(10, 2, 2) is not None and "/newer/" in asked[-1]
    # A tile that just does not exist does not ask for the address over and over.
    before = asked.count(onlinemap.TILEJSON)
    online._outdated()
    online._template()
    assert asked.count(onlinemap.TILEJSON) == before
