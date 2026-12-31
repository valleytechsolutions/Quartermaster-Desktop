"""Isolated, local-only packaged MapLibre renderer check."""

import json
import os
from pathlib import Path
import sys
import tempfile


def run(report=None):
    """Render a synthetic background and optionally write a JSON result.

    This is a separate-process packaging check, before preferences, accounts,
    the controller or hardware discovery are loaded. No map service is used.
    """
    with tempfile.TemporaryDirectory(prefix="qmdesk-map-check-") as temporary:
        for key in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            os.environ[key] = temporary
        os.environ["QUARTERMASTER_CONFIG"] = str(Path(temporary) / "config.json")
        os.environ["QUARTERMASTER_ACCOUNTS"] = str(Path(temporary) / "accounts.json")
        os.environ["QMDESK_OFFLINE"] = "1"
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if sys.platform == "win32":
            # This standalone check uses Windows' WARP software device, which
            # remains available on headless build runners. The normal app never
            # enters this path or changes its selected renderer/driver policy.
            os.environ["QSG_RHI_BACKEND"] = "d3d11"
            os.environ["QSG_RHI_PREFER_SOFTWARE_RENDERER"] = "1"
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--ignore-gpu-blocklist"
        details = {}
        code = _render(details)
        if report:
            from PySide6 import __version__
            from PySide6.QtWebEngineCore import qWebEngineChromiumVersion
            Path(report).write_text(json.dumps({"passed": code == 0, "qt": __version__,
                                              "chromium": qWebEngineChromiumVersion(),
                                              "network": "blocked", "hardware": "unused", **details}, indent=2) + "\n",
                                    encoding="utf-8")
        return code


def _render(details):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, QUrl
    from PySide6.QtWidgets import QApplication
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class LocalRequests(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if info.requestUrl().scheme() not in ("file", "data", "qrc", "chrome", "about", "blob"):
                info.block(True)

    app = QApplication([])
    profile = QWebEngineProfile(app)  # unnamed profiles never persist cookies or browser history
    guard = LocalRequests(profile)
    profile.setUrlRequestInterceptor(guard)
    view = QWebEngineView()
    page = QWebEnginePage(profile, view)
    view.setPage(page)
    view.resize(400, 300)
    timer = QTimer(app)
    timer.setInterval(100)
    deadline = QTimer(app)
    deadline.setSingleShot(True)
    result = {"code": 1, "pending": False, "finished": False}

    def finish(code):
        if result["finished"]:
            return
        result["finished"] = True
        result["code"] = code
        timer.stop()
        deadline.stop()
        app.quit()

    def checked(value):
        result["pending"] = False
        if result["finished"]:
            return
        if value == "ready":
            timer.stop()
            page.runJavaScript("JSON.stringify(window.qmRendererDetails)", verified)
        elif value == "failed":
            finish(1)

    def verified(value):
        if result["finished"]:
            return
        try:
            details.update(json.loads(value))
        except (TypeError, ValueError):
            finish(1)
        else:
            finish(0)

    def poll():
        if not result["pending"]:
            result["pending"] = True
            page.runJavaScript("window.qmRendererStatus || 'waiting'", checked)

    timer.timeout.connect(poll)
    deadline.timeout.connect(lambda: finish(1))
    assets = Path(__file__).resolve().parent / "assets" / "maplibre"
    page.setHtml("""<!doctype html><html><head><meta charset="utf-8">
<link href="maplibre-gl.css" rel="stylesheet"></head><body style="margin:0">
<div id="map" style="width:400px;height:300px"></div><script src="maplibre-gl.js"></script>
<script>window.qmRendererStatus = 'waiting';
try {
  const map = new maplibregl.Map({container:'map', interactive:false, attributionControl:false,
    preserveDrawingBuffer:true,
    style:{version:8, sources:{}, layers:[{id:'background',type:'background',
      paint:{'background-color':'#18402f'}}]}, center:[0,0], zoom:1});
  map.on('idle', () => {
    const canvas = map.getCanvas();
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    const pixels = new Uint8Array(4);
    if (!gl || gl.isContextLost()) { window.qmRendererStatus = 'failed'; return; }
    gl.readPixels(100,100,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
    const debug = gl.getExtension('WEBGL_debug_renderer_info');
    window.qmRendererDetails = {pixels:Array.from(pixels),
      renderer:gl.getParameter(debug ? debug.UNMASKED_RENDERER_WEBGL : gl.RENDERER),
      vendor:gl.getParameter(debug ? debug.UNMASKED_VENDOR_WEBGL : gl.VENDOR),
      version:gl.getParameter(gl.VERSION)};
    window.qmRendererStatus = pixels[0] === 24 && pixels[1] === 64 && pixels[2] === 47 && pixels[3] === 255
      ? 'ready' : 'failed';
  });
  map.on('error', () => { window.qmRendererStatus = 'failed'; });
} catch (error) { window.qmRendererStatus = 'failed'; }
</script></body></html>""", QUrl.fromLocalFile(str(assets / "check.html")))
    view.show()
    timer.start()
    deadline.start(45000)
    app.exec()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    view.close()
    view.deleteLater()
    profile.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return result["code"]
