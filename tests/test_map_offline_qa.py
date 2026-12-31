"""Independent offline-startup, saved-region replacement and local map-route checks."""
import gzip
import json
import os
import threading
import time
from urllib.parse import urlsplit

import pytest
from PySide6.QtWidgets import QApplication

from mapfixture import layer, write_pmtiles
from qmdesk import maplibre, offline, onlinemap, tilemap


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def no_network(*_args, **_kwargs):
    pytest.fail("Offline map checks must not request an external resource")


def test_saved_offline_preference_applies_before_first_map_without_settings(app, tmp_path, monkeypatch):
    from quartermaster import config
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow

    monkeypatch.setenv("QMDESK_OFFLINE", "1")
    monkeypatch.setattr(tilemap, "SOURCE", {"mode": "auto"})
    monkeypatch.setattr(onlinemap, "_network_enabled", True)
    monkeypatch.setattr(onlinemap, "_source", None)
    observed = []
    original = tilemap.TileMap.__init__

    def record_mode(widget, *args, **kwargs):
        observed.append(tilemap.SOURCE["mode"])
        original(widget, *args, **kwargs)

    monkeypatch.setattr(tilemap.TileMap, "__init__", record_mode)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs["map_source"] = "offline"
    window = None
    try:
        window = MainWindow(ctl, splash=False)
        assert window.pages.loaded("Settings") is None
        assert observed and set(observed) == {"offline"}
        assert tilemap.SOURCE["mode"] == "offline"
        assert onlinemap._network_enabled is False
    finally:
        if window is not None:
            window.close()
        ctl.close()
        app.processEvents()


def test_saved_region_can_replace_file_open_in_both_renderers(tmp_path):
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"previous tile")})
    original = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    libraries = [offline.Library(folder), offline.Library(folder)]
    try:
        for library in libraries:
            assert library.scan(force=True)[0].tile(0, 0, 0) == b"previous tile"
        write_pmtiles(build, {(0, 0, 0): gzip.compress(b"replacement tile with updated streets")})
        job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build))
        job._run()
        assert job.state["finished"] and job.state["error"] is None
        assert job.state["path"] == str(original)
        for library in libraries:
            assert library.scan(force=True)[0].tile(0, 0, 0) == b"replacement tile with updated streets"
        assert not list(folder.glob("*.part"))
    finally:
        for library in libraries:
            for item in library.files:
                item.close()


def test_region_publication_waits_for_active_tile_read_then_refreshes_reader(tmp_path, monkeypatch):
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"previous tile")})
    saved = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    reader = offline.MapFile(saved)
    entered, release, publishing = threading.Event(), threading.Event(), threading.Event()
    result, errors = [], []
    connection = reader.db
    original_publish = offline._publish

    class BlockedConnection:
        def execute(self, *args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Synthetic reader was not released")
            return connection.execute(*args, **kwargs)

        def close(self):
            connection.close()

    def read_tile():
        try:
            result.append(reader.tile(0, 0, 0))
        except BaseException as exc:
            errors.append(exc)

    def publish(part, final):
        publishing.set()
        return original_publish(part, final)

    reader.db = BlockedConnection()
    monkeypatch.setattr(offline, "_publish", publish)
    worker = threading.Thread(target=read_tile)
    job = None
    try:
        worker.start()
        assert entered.wait(3)
        write_pmtiles(build, {(0, 0, 0): gzip.compress(b"replacement tile")})
        job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).start()
        assert publishing.wait(3)
        assert not job.state["finished"]
        release.set()
        worker.join(3)
        job.wait(3)
        assert not worker.is_alive() and not job._thread.is_alive()
        assert not errors and result == [b"previous tile"]
        assert job.state["finished"] and job.state["error"] is None
        assert reader.tile(0, 0, 0) == b"replacement tile"
    finally:
        release.set()
        worker.join(5)
        if job is not None:
            job.wait(5)
        reader.close()


def test_failed_region_publication_reopens_previous_readers_and_allows_retry(tmp_path, monkeypatch):
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"previous tile")})
    saved = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    reader = offline.MapFile(saved)
    original_bytes = saved.read_bytes()
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"replacement tile")})

    def fail_replace(*_args):
        raise OSError("Synthetic replacement failure")

    try:
        with monkeypatch.context() as failed:
            failed.setattr(offline.os, "replace", fail_replace)
            job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build))
            job._run()
        assert job.state["error"] == "Synthetic replacement failure"
        assert job.state["path"] is None
        assert saved.read_bytes() == original_bytes
        assert reader.tile(0, 0, 0) == b"previous tile"
        assert not list(folder.glob("*.part"))
        retry = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build))
        retry._run()
        assert retry.state["error"] is None
        assert reader.tile(0, 0, 0) == b"replacement tile"
    finally:
        reader.close()


def test_transient_reader_reopen_error_does_not_misreport_completed_publication(tmp_path, monkeypatch):
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"previous tile")})
    saved = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    library = offline.Library(folder)
    reader = library.scan(force=True)[0]
    revision = library.revision
    open_reader = reader._open
    attempted = []

    def interrupted_reopen():
        open_reader()
        attempted.append(True)
        if len(attempted) == 1:
            raise OSError("Synthetic transient reader reopen failure")

    monkeypatch.setattr(reader, "_open", interrupted_reopen)
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"replacement tile")})
    try:
        job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build))
        job._run()
        assert job.state["finished"] and job.state["error"] is None
        assert job.state["path"] == str(saved)
        assert library.revision > revision
        assert reader.tile(0, 0, 0) == b"replacement tile"
        assert len(attempted) == 2
        assert not list(folder.glob("*.part"))
    finally:
        reader.close()


def test_replaced_region_updates_metadata_and_invalidates_rendered_tiles(app, tmp_path):
    from qmdesk.vector import TileRenderer

    polygon = [[(0, 0), (4096, 0), (4096, 4096), (0, 4096)]]
    water = layer("water", [(3, {"kind": "lake"}, polygon)])
    park = layer("landuse", [(3, {"kind": "park"}, polygon)])
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(water)})
    offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder, source=str(build)).extract()
    library = offline.Library(folder)
    reader = library.scan(force=True)[0]
    renderer = TileRenderer(library)

    def rendered():
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            image = renderer.get(0, 0, 0)
            if image is not None and image is not False:
                return image
            app.processEvents()
            time.sleep(.01)
        pytest.fail("Synthetic map tile did not render")

    try:
        original_image = rendered()
        assert not original_image.isNull()
        assert reader.maxzoom == 0 and reader.bounds == (-1, -1, 1, 1)
        write_pmtiles(build, {(0, 0, 0): gzip.compress(park), (1, 0, 0): gzip.compress(park)})
        offline.Download("Saved", (-2, -3, 4, 5), 1, folder=folder, source=str(build)).extract()
        assert reader.maxzoom == 1 and reader.bounds == (-2, -3, 4, 5)
        assert renderer.cached((0, 0, 0, 1.0)) is None
        replacement_image = rendered()
        assert not replacement_image.isNull()
        assert original_image.pixelColor(128, 128) != replacement_image.pixelColor(128, 128)
    finally:
        for item in library.files:
            item.close()


def test_offline_style_assets_and_cached_glyphs_have_no_external_routes(tmp_path):
    fonts = tmp_path / "fonts"
    glyph = fonts / "Noto Sans Regular" / "0-255.pbf"
    glyph.parent.mkdir(parents=True)
    glyph.write_bytes(b"cached glyph range")
    source = onlinemap.OnlineVector(tmp_path / "vectors", fetch=no_network)
    server = maplibre.Server(library=offline.Library(tmp_path / "maps"), online=source,
                            fetch=no_network, fonts=fonts, mode=lambda: "offline")
    base = "/%s/" % server.token
    status, _, body = server.answer(base + "style.json")
    assert status == 200
    style = json.loads(body)
    urls = [style["glyphs"]]
    urls.extend(url for value in style["sources"].values() for url in value["tiles"])
    assert all(urlsplit(url).hostname == "127.0.0.1" for url in urls)
    assert "sprite" not in style
    assert server.answer(base + "page.html")[0] == 200
    assert server.answer(base + "maplibre-gl.js")[0] == 200
    assert server.answer(base + "maplibre-gl.css")[0] == 200
    assert server.answer(base + "fonts/Noto%20Sans%20Regular/0-255.pbf") == (
        200, "application/x-protobuf", b"cached glyph range")
    assert server.answer(base + "fonts/Noto%20Sans%20Regular/256-511.pbf")[0] == 404
    assert server.answer(base + "o/14/3000/6000.pbf")[2] == b""
    server.prefetch_fonts()
    assert glyph.read_bytes() == b"cached glyph range"
    assert list(fonts.rglob("*.pbf")) == [glyph]
    assert source.pending() == source.fetched == server.failed == 0


def test_glyph_cache_trims_oldest_at_small_budget_and_reuses_newest_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(maplibre, "FONT_CACHE_BYTES", 8)
    monkeypatch.setattr(maplibre, "FONT_RANGE_BYTES", 4)
    fonts = tmp_path / "fonts"
    folder = fonts / "Noto Sans Regular"
    folder.mkdir(parents=True)
    oldest = folder / "0-255.pbf"
    recent = folder / "256-511.pbf"
    oldest.write_bytes(b"old1")
    recent.write_bytes(b"old2")
    os.utime(oldest, (1000, 1000))
    os.utime(recent, (2000, 2000))
    server = maplibre.Server(library=offline.Library(tmp_path / "maps"), fonts=fonts,
                            fetch=lambda *_args: b"new3", mode=lambda: "auto")
    assert server.font("Noto Sans Regular", "512-767") == b"new3"
    assert not oldest.exists()
    assert recent.read_bytes() == b"old2"
    assert sum(path.stat().st_size for path in fonts.rglob("*.pbf")) == 8
    restarted = maplibre.Server(library=offline.Library(tmp_path / "maps"), fonts=fonts,
                               fetch=no_network, mode=lambda: "offline")
    restarted.prefetch_fonts()
    assert restarted.font("Noto Sans Regular", "256-511") == b"old2"
    assert restarted.font("Noto Sans Regular", "512-767") == b"new3"
    assert restarted.font("Noto Sans Regular", "0-255") is None
    assert sum(path.stat().st_size for path in fonts.rglob("*.pbf")) == 8


@pytest.mark.parametrize("data", [b"", b"12345"])
def test_empty_or_oversized_glyph_response_is_not_saved(tmp_path, monkeypatch, data):
    monkeypatch.setattr(maplibre, "FONT_RANGE_BYTES", 4)
    fonts = tmp_path / "fonts"
    server = maplibre.Server(library=offline.Library(tmp_path / "maps"), fonts=fonts,
                            fetch=lambda *_args: data, mode=lambda: "auto")
    assert server.font("Noto Sans Regular", "0-255") is None
    assert not list(fonts.rglob("*"))


def test_oversized_existing_glyph_is_not_served_or_refetched_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(maplibre, "FONT_RANGE_BYTES", 4)
    fonts = tmp_path / "fonts"
    path = fonts / "Noto Sans Regular" / "0-255.pbf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"oversized cached range")
    server = maplibre.Server(library=offline.Library(tmp_path / "maps"), fonts=fonts,
                            fetch=no_network, mode=lambda: "offline")
    assert server.font("Noto Sans Regular", "0-255") is None
    assert path.read_bytes() == b"oversized cached range"


def test_offline_environment_disables_web_engine_source_and_font_prefetch(tmp_path, monkeypatch):
    monkeypatch.setenv("QMDESK_OFFLINE", "1")
    monkeypatch.setattr(maplibre, "ENGINE", {"name": "builtin", "failed": ""})
    monkeypatch.setattr(maplibre, "_server", None)
    monkeypatch.setattr(maplibre, "font_cache", lambda: tmp_path / "fonts")
    monkeypatch.setattr(maplibre.Server, "start", lambda self: self)
    monkeypatch.setattr(offline, "MAPS", tmp_path / "maps")
    monkeypatch.setattr(onlinemap, "source", no_network)
    monkeypatch.setattr(onlinemap, "_get", no_network)

    class ImmediateThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(maplibre.threading, "Thread", ImmediateThread)
    assert maplibre.prepare({"map_engine": "maplibre"}) == "builtin"
    server = maplibre.server()
    assert server.online is None
    assert server.font("Noto Sans Regular", "0-255") is None
    assert server.online_tile(0, 0, 0) == b""
    assert not list(tmp_path.rglob("*.pbf"))


def test_offline_policy_precedes_creation_of_shared_vector_source(tmp_path, monkeypatch):
    monkeypatch.setattr(tilemap, "SOURCE", {"mode": "auto"})
    monkeypatch.setattr(onlinemap, "_source", None)
    monkeypatch.setattr(onlinemap, "_network_enabled", True)
    monkeypatch.setattr(onlinemap, "CACHE", tmp_path / "vectors")
    monkeypatch.setattr(onlinemap, "_get", no_network)
    path = tmp_path / "vectors" / "0" / "0" / "0.pbf"
    path.parent.mkdir(parents=True)
    path.write_bytes(gzip.compress(b"cached vector"))
    os.utime(path, (1, 1))
    tilemap.set_source("offline")
    source = onlinemap.source()
    assert source.network_enabled is False
    assert source.fetch_now(0, 0, 0) == b"cached vector"
    assert source.fetch_now(1, 0, 0) is None
    assert source.pending() == source.fetched == 0


def test_short_http_tile_body_preserves_existing_saved_region(tmp_path, monkeypatch):
    build = tmp_path / "build.pmtiles"
    folder = tmp_path / "maps"
    write_pmtiles(build, {(0, 0, 0): gzip.compress(b"new vector tile")})
    archive = build.read_bytes()
    header = offline.parse_header(archive)
    folder.mkdir()
    saved = folder / "Saved.mbtiles"
    saved.write_bytes(b"previous saved map")
    reads = []

    class Reply:
        status = 206

        def __init__(self, request):
            start, end = request.headers["Range"][6:].split("-")
            self.start, self.end = int(start), int(end)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, size=-1):
            assert size == self.end - self.start + 2
            reads.append(size)
            data = archive[self.start:self.end + 1]
            return data[:-1] if self.start == header["data_offset"] else data

    monkeypatch.setattr(offline.urllib.request, "urlopen", lambda request, **_kwargs: Reply(request))
    job = offline.Download("Saved", (-1, -1, 1, 1), 0, folder=folder,
                           source="https://example.invalid/build.pmtiles")
    job._run()
    assert "Incomplete map tile download" in job.state["error"]
    assert job.state["path"] is None and job.state["finished"]
    assert saved.read_bytes() == b"previous saved map"
    assert sorted(path.name for path in folder.iterdir()) == [saved.name]
    assert reads and max(reads) <= 16385
