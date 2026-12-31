"""Map caches and saved regions survive restart without requiring the network."""
import gzip
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from mapfixture import write_pmtiles
from qmdesk import maplibre, offline, onlinemap, tilemap
from qmdesk.vector import TileRenderer
from test_onlinemap import omt_tile


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def no_network(*args, **kwargs):
    pytest.fail("Saved map verification must not fetch from the network")


def cache_tile(folder):
    cached = onlinemap.OnlineVector(folder, fetch=no_network)
    path = cached._file(14, 3000, 6000)
    path.parent.mkdir(parents=True)
    path.write_bytes(omt_tile())
    os.utime(path, (1, 1))  # Stale cached tiles must also remain usable offline.
    return path


def test_fresh_source_and_maplibre_server_use_stale_cache_without_network(tmp_path):
    path = cache_tile(tmp_path / "vector")
    restarted = onlinemap.OnlineVector(tmp_path / "vector", fetch=no_network)
    server = maplibre.Server(library=offline.Library(tmp_path / "maps"), online=restarted,
                            fonts=tmp_path / "fonts", mode=lambda: "offline")
    expected = gzip.decompress(path.read_bytes())
    assert server.online_tile(14, 3000, 6000) == expected
    assert server.online_tile(14, 3001, 6000) == b""
    assert restarted.pending() == server.failed == restarted.fetched == 0
    restarted.set_network_enabled(False)
    assert restarted.usable(16, 12000, 24000)
    assert restarted.tile(14, 3000, 6000) == expected
    assert restarted.fetch_now(14, 3001, 6000) is None
    assert not restarted.usable(14, 3001, 6000)
    assert restarted.pending() == 0


def test_builtin_offline_mode_draws_persisted_vector_cache(app, tmp_path, monkeypatch):
    cache_tile(tmp_path / "vector")
    source = onlinemap.OnlineVector(tmp_path / "vector", fetch=no_network)
    monkeypatch.delenv("QMDESK_OFFLINE", raising=False)
    monkeypatch.setattr(onlinemap, "_source", source)
    monkeypatch.setattr(tilemap, "_online_renderer", TileRenderer(onlinemap.OnlineLibrary(source)))
    monkeypatch.setattr(tilemap, "_renderer", TileRenderer(offline.Library(tmp_path / "maps")))
    tilemap.set_source("offline")
    widget = tilemap.TileMap(cache=tmp_path / "raster")
    try:
        image = None
        end = time.monotonic() + 4
        while image is None and time.monotonic() < end:
            image = widget._tile(14, 3000, 6000)
            app.processEvents()
            time.sleep(.01)
        assert image is not None and not image.isNull()
        assert image.text("vector") == "1"
        assert source.pending() == source.fetched == 0
    finally:
        tilemap.set_source("auto")
        widget.close()


def test_saved_region_reopens_in_a_new_library(tmp_path):
    build = tmp_path / "build.pmtiles"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"saved vector tile")})
    folder = tmp_path / "maps"
    saved = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    first = offline.Library(folder)
    assert first.scan(force=True)[0].tile(0, 0, 0) == b"saved vector tile"
    first.files[0].close()
    reopened = offline.Library(folder)
    try:
        files = reopened.scan(force=True)
        assert len(files) == 1 and files[0].path == saved
        assert files[0].tile(0, 0, 0) == b"saved vector tile"
        assert not list(folder.glob("*.part"))
    finally:
        for item in reopened.files:
            item.close()


@pytest.mark.parametrize("failure", ["short", "cancel"])
def test_failed_download_preserves_existing_region_and_removes_partial(tmp_path, monkeypatch, failure):
    build = tmp_path / "build.pmtiles"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"new tile")})
    folder = tmp_path / "maps"
    folder.mkdir()
    destination = folder / "Saved.mbtiles"
    destination.write_bytes(b"previous saved region")
    job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build))
    header = offline.PMTiles(offline.FileSource(build)).header

    class Interrupted(offline.FileSource):
        def read(self, offset, length):
            data = super().read(offset, length)
            if offset == header["data_offset"]:
                if failure == "short":
                    return data[:-1]
                job.cancel.set()
            return data

    monkeypatch.setattr(offline, "open_source", lambda *_: Interrupted(build))
    job._run()
    assert job.state["finished"] and job.state["error"] and job.state["path"] is None
    assert destination.read_bytes() == b"previous saved region"
    assert [path.name for path in folder.iterdir()] == ["Saved.mbtiles"]


def test_server_ignoring_range_is_read_with_a_bound_and_rejected(monkeypatch):
    reads = []

    class Reply:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, size=-1):
            assert size > 0, "A whole archive must never be read into memory"
            reads.append(size)
            return b"x" * size

    monkeypatch.setattr(offline.urllib.request, "urlopen", lambda *a, **k: Reply())
    with pytest.raises(ValueError, match="byte range"):
        offline.HttpSource("https://example.invalid/build.pmtiles").read(100, 200)
    assert reads == [201]


def test_empty_region_is_not_reported_as_saved(tmp_path):
    build = tmp_path / "build.pmtiles"
    write_pmtiles(build, {(3, 0, 0): gzip.compress(b"distant tile")})
    job = offline.Download("Empty", (-1, -1, 1, 1), 3, folder=tmp_path / "maps", source=str(build))
    job._run()
    assert "no tiles" in job.state["error"] and job.state["path"] is None
    assert not list(tmp_path.rglob("*.mbtiles"))


def test_bundled_maplibre_is_available_without_source_install(monkeypatch):
    monkeypatch.setattr(maplibre.sys, "frozen", True, raising=False)
    monkeypatch.setattr(maplibre, "available", lambda: True)
    assert maplibre.install_unavailable() == ""
    monkeypatch.setattr(maplibre, "available", lambda: False)
    assert "does not include" in maplibre.install_unavailable()
