"""MapLibre failures restore the built-in map without harming normal view disposal."""

import sys
from types import ModuleType, SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from qmdesk import maplibre
from qmdesk.tilemap import TileMap


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def engine(app, monkeypatch):
    # Native Qt ownership and signals, without starting Chromium or networking.
    class Page(QObject):
        renderProcessTerminated = Signal(object, int)

        def __init__(self, parent):
            super().__init__(parent)
            self.scripts = []

        def setBackgroundColor(self, color):
            pass

        def runJavaScript(self, script):
            self.scripts.append(script)

    class View(QWidget):
        titleChanged = Signal(str)
        loadFinished = Signal(bool)

        def setPage(self, page):
            self._page = page

        def page(self):
            return self._page

        def setHtml(self, html, url):
            self.html = html

    core = ModuleType("PySide6.QtWebEngineCore")
    core.QWebEnginePage = Page
    widgets = ModuleType("PySide6.QtWebEngineWidgets")
    widgets.QWebEngineView = View
    monkeypatch.setitem(sys.modules, core.__name__, core)
    monkeypatch.setitem(sys.modules, widgets.__name__, widgets)
    monkeypatch.setattr(maplibre, "ENGINE", {"name": "maplibre", "failed": ""})
    monkeypatch.setattr(maplibre, "_engines", [])
    server = SimpleNamespace(base=lambda: "http://127.0.0.1:1/test/", page=lambda *args: "synthetic",
                             style_zoom=None, online=None)
    monkeypatch.setattr(maplibre, "server", lambda: server)
    parent = QWidget()
    parent.messages = []
    parent.toast = lambda *args: parent.messages.append(args)
    tile = TileMap(parent=parent, online=False)
    tile.resize(300, 200)
    base = maplibre.Engine(tile)
    tile.base = base
    try:
        yield base
    finally:
        base.close()
        parent.deleteLater()
        for _ in range(2):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()


@pytest.mark.parametrize("ready", [False, True])
@pytest.mark.parametrize("failure", ["graphics", "process", "page"])
def test_fatal_failure_restores_built_in_tiles_before_or_after_ready(engine, ready, failure):
    if ready:
        engine.view.titleChanged.emit("qm:ready")
        assert engine.ready and not engine._deadline.isActive()
    else:
        assert engine._deadline.isActive()
    native = []
    engine.map._tile = lambda *key: native.append(key)
    if failure == "graphics":
        engine.view.titleChanged.emit("qm:error:WebGL context lost")
    elif failure == "process":
        engine.view.page().renderProcessTerminated.emit("CrashedTerminationStatus", 9)
    else:
        engine.view.loadFinished.emit(False)
    assert engine.failed and not engine.ready and engine.map.base is None
    assert not engine._deadline.isActive() and not engine._retry.isActive()
    assert not maplibre.wanted() and engine not in maplibre._engines
    assert len(engine.map.window().messages) == 1
    engine.map.grab()
    assert native  # The real TileMap paint path resumes its built-in tiles.
    # A late load title or duplicate error must not revive a failed web view.
    engine._title("qm:ready")
    engine._terminated("CrashedTerminationStatus", 10)
    engine.refresh()
    engine.sync()
    assert not engine.ready and len(engine.map.window().messages) == 1


def test_never_ready_deadline_restores_map(engine):
    assert engine._deadline.interval() == maplibre.READY_S * 1000
    engine._deadline.timeout.emit()
    assert engine.failed and engine.map.base is None
    assert "did not draw" in maplibre.ENGINE["failed"]


def test_normal_close_keeps_maplibre_available_for_the_next_view(engine):
    engine._title("qm:ready")
    engine.close()
    engine.close()
    engine.view.titleChanged.emit("qm:ready")
    engine.view.loadFinished.emit(False)
    engine.view.page().renderProcessTerminated.emit("NormalTerminationStatus", 0)
    assert not engine.ready and not engine.failed and engine.map.base is None
    assert maplibre.wanted() and not maplibre.ENGINE["failed"]
    assert not engine.map.window().messages and not maplibre._engines
    next_map = TileMap(parent=engine.map.parentWidget(), online=False)
    next_engine = maplibre.attach(next_map)
    assert next_engine is not None
    next_engine.close()


def test_deleting_map_releases_sibling_web_view_without_global_failure(app, engine):
    view = engine.view
    engine._title("qm:ready")
    engine.map.deleteLater()
    for _ in range(2):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
    assert not isValid(engine.map) and not isValid(view)
    assert engine._closed and not maplibre._engines and maplibre.wanted()
    # Queued Python callbacks retained past native disposal are harmless.
    engine._title("qm:ready")
    engine._loaded(False)
    engine._terminated("KilledTerminationStatus", 1)
    engine.refresh()
    engine.sync()
    assert not maplibre.ENGINE["failed"]


def test_deleting_web_view_restores_tiles_without_poisoning_later_maps(app, engine):
    engine._title("qm:ready")
    engine.view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert isValid(engine.map) and not isValid(engine.view)
    assert not engine.ready and engine.map.base is None
    assert not engine.map.window().messages and not maplibre._engines and maplibre.wanted()


@pytest.fixture
def page_js(app):
    js = QJSEngine()
    setup = """
        var windowEvents = {};
        var window = {addEventListener: function(name, callback) { windowEvents[name] = callback; }};
        var document = {title: ''};
        var maplibregl = {Map: function() {
          this.events = {}; this.done = false;
          this.on = function(name, callback) { this.events[name] = callback; };
          this.loaded = function() { return this.done; };
          this.jumpTo = function() {}; this.setStyle = function() {}; this.getSource = function() {};
        }};
    """
    assert not js.evaluate(setup).isError()
    html = maplibre.PAGE % {"bg": "#000", "lat": 0, "lon": 0, "zoom": 1}
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    result = js.evaluate(script)
    assert not result.isError(), result.toString()
    return js


@pytest.mark.parametrize("event", [
    "map.events.webglcontextlost()",
    "windowEvents.error({message:'Could not compile fragment shader: failure'})",
    "windowEvents.unhandledrejection({reason:new Error('WebGL context lost')})",
    "map.events.error({error:new Error('Could not compile vertex shader')})",
])
def test_page_reports_post_ready_graphics_failure_once(page_js, event):
    page_js.evaluate("map.done=true; map.events.load()")
    assert page_js.evaluate("document.title").toString() == "qm:ready"
    assert not page_js.evaluate(event).isError()
    title = page_js.evaluate("document.title").toString()
    assert title.startswith("qm:error:")
    page_js.evaluate("map.events.load(); map.events.webglcontextlost()")
    assert page_js.evaluate("document.title").toString() == title


@pytest.mark.parametrize("ready", [False, True])
def test_recoverable_source_errors_do_not_disable_the_map(page_js, ready):
    if ready:
        page_js.evaluate("map.done=true; map.events.load()")
    title = page_js.evaluate("document.title").toString()
    for _ in range(20):
        page_js.evaluate("map.events.error({error:new Error('HTTP 503 tile unavailable'),sourceId:'online',tile:{}})")
        page_js.evaluate("map.events.error({error:{message:'HTTP 404 missing glyph',status:404,url:'/fonts/0-255.pbf'}})")
        page_js.evaluate("windowEvents.unhandledrejection({reason:new Error('temporary fetch failure')})")
    assert page_js.evaluate("document.title").toString() == title
    assert page_js.evaluate("qmErrors.length").toInt() <= 8
    assert not page_js.evaluate("qmFailed").toBool()


def test_initial_style_failure_is_bounded_and_cannot_turn_ready_later(page_js):
    page_js.evaluate("map.events.error({error:new Error('invalid style '+ 'x'.repeat(10000))})")
    title = page_js.evaluate("document.title").toString()
    assert title.startswith("qm:error:invalid style") and len(title) <= 309
    page_js.evaluate("map.done=true; map.events.load()")
    assert page_js.evaluate("document.title").toString() == title
