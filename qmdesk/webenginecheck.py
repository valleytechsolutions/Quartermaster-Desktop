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
            # Keep WebGL on WARP but composite this offscreen page in software.
            # D3D shared-image composition can lose its context on hosted VMs.
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--ignore-gpu-blocklist --disable-gpu-compositing"
        details = {"compositor": "software" if sys.platform == "win32" else "default"}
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

    class CheckPage(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):
            messages = details.setdefault("console", [])
            if len(messages) < 8:
                messages.append(str(message)[:300])

    app = QApplication([])
    profile = QWebEngineProfile(app)  # unnamed profiles never persist cookies or browser history
    guard = LocalRequests(profile)
    profile.setUrlRequestInterceptor(guard)
    view = QWebEngineView()
    page = CheckPage(profile, view)
    view.setPage(page)
    view.resize(400, 300)
    timer = QTimer(app)
    timer.setInterval(100)
    deadline = QTimer(app)
    deadline.setSingleShot(True)
    result = {"code": 1, "pending": False, "finished": False}
    details.update(load_finished=None, javascript_state="not-started")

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
        try:
            state = json.loads(value)
        except (TypeError, ValueError):
            return
        details.update(javascript_state=state.get("state", "waiting"),
                       document_state=state.get("document"), visibility=state.get("visibility"))
        if state.get("details"):
            details.update(state["details"])
        if state.get("error"):
            details["error"] = str(state["error"])[:300]
        if state.get("state") == "ready":
            finish(0)
        elif state.get("state") == "failed":
            finish(1)

    def loaded(ok):
        details["load_finished"] = bool(ok)
        if not ok:
            details["error"] = "Synthetic page failed to load"
            finish(1)

    def terminated(status, code):
        if result["finished"]:
            return
        details["render_process_exit"] = {"status": status.name, "code": code}
        finish(1)

    def timed_out():
        details["error"] = "Timed out waiting for the synthetic map pixels"
        finish(1)

    def poll():
        if not result["pending"]:
            result["pending"] = True
            page.runJavaScript("JSON.stringify({state:window.qmRendererStatus || 'waiting',"
                               "document:document.readyState,visibility:document.visibilityState,"
                               "details:window.qmRendererDetails,error:window.qmRendererError})", checked)

    page.loadFinished.connect(loaded)
    page.renderProcessTerminated.connect(terminated)
    timer.timeout.connect(poll)
    deadline.timeout.connect(timed_out)
    assets = Path(__file__).resolve().parent / "assets" / "maplibre"
    details["assets"] = {name: (assets / name).is_file() for name in ("maplibre-gl.js", "maplibre-gl.css")}
    page.setHtml("""<!doctype html><html><head><meta charset="utf-8">
<link href="maplibre-gl.css" rel="stylesheet"></head><body style="margin:0">
<div id="map" style="width:400px;height:300px"></div><script src="maplibre-gl.js"></script>
<script>window.qmRendererStatus = 'constructing';
window.addEventListener('error', e => {
  window.qmRendererError = e.message;
  window.qmRendererStatus = 'failed';
});
try {
  const map = new maplibregl.Map({container:'map', interactive:false, attributionControl:false,
    preserveDrawingBuffer:true,
    style:{version:8, sources:{}, layers:[{id:'background',type:'background',
      paint:{'background-color':'#18402f'}}]}, center:[0,0], zoom:1});
  window.qmRendererStatus = 'waiting-for-idle';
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
  map.on('error', e => { window.qmRendererError = String(e.error || e); window.qmRendererStatus = 'failed'; });
} catch (error) { window.qmRendererError = String(error); window.qmRendererStatus = 'failed'; }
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
