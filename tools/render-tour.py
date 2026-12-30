"""Render silent, synthetic-data tours of the real Qt interface for GitHub.

Run with Python and the app requirements installed. No hardware, account or map
service is used. Outputs have a visible demo label and static PNG alternatives.
"""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time

from demo_environment import isolate, load_fonts

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "media")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="qmdesk-tour-") as folder:
        isolate(folder)
        render(Path(folder), args.output)


def render(work, output):
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    import qmdesk  # noqa: F401
    assert qmdesk.__version__
    from quartermaster import config
    from mapfixture import make_town
    from qmdesk import offline, qtgc, roads, theme, tilemap
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow

    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    load_fonts()
    theme.load_fonts()
    qtgc.install()
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)
    cfg = config.load(os.devnull)
    cfg.update(drive_alert_tones=False, recon_sound=False, auto_upload=False)
    ctl = Controller(cfg=cfg, root=work / "drive", demo=True)
    ctl.prefs.update(voice=False, drive_summary=False, sky_online=False, sky_types_auto=False, sidebar="wide")
    window = MainWindow(ctl, splash=False)
    window.resize(1280, 800)
    window.show()

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
        ctl.tick()
        window.refresh()
        app.processEvents()

    def frame(title):
        image = QImage(1280, 836, QImage.Format.Format_RGBA8888)
        image.fill(QColor(theme.BG))
        painter = QPainter(image)
        painter.drawPixmap(0, 0, window.grab())
        painter.setFont(theme.ui_font(10))
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(18, 824, title + "  |  Simulated data · offline demo")
        painter.end()
        image = image.scaledToWidth(960, Qt.TransformationMode.SmoothTransformation)
        return Image.frombytes("RGBA", (image.width(), image.height()), bytes(image.constBits()),
                               "raw", "RGBA", image.bytesPerLine()).convert("RGB")

    def save(name, frames):
        frames[-1].save(output / (name + ".png"))
        frames = [f.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for f in frames]
        duration = [200] * len(frames)
        duration[-1] = 1600
        path = output / (name + ".gif")
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration,
                       loop=0, optimize=True, disposal=2)
        print(f"{name}: {len(frames)} frames, {path.stat().st_size:,} bytes", flush=True)

    try:
        pump(.5)
        fix = ctl.gps_fix()
        lat, lon = fix["latitude"], fix["longitude"]
        maps = work / "maps"
        maps.mkdir()
        make_town(maps / "Demo.pmtiles", offline.area_around(lat, lon, 7), maxzoom=15)
        library = offline.Library(maps)
        tilemap.renderer().library = library
        tilemap.set_source("offline")
        window.open_page("Wardrive")
        ctl.start_wardrive()
        pump(5)
        frames = []
        for _ in range(60):
            pump(.2)
            frames.append(frame("Live wardrive · map, counts and device list"))
        save("wardrive-tour", frames)
        ctl.stop_wardrive(upload=False)
        pump(.3)
        if window.summary is not None:
            window.summary.close()

        window.open_page("Plan")
        page = window.pages["Plan"]
        page.planner.net = roads.RoadNetwork(library, online=None)
        page.set_mode("start")
        page._tap(lat - .002, lon - .002)
        page.set_mode("stops")
        page._tap(lat + .010, lon + .012)
        page.name.setText("Downtown discovery")
        page.workspace.notes.setPlainText("Check the offline maps and review the route before departure.")
        frames = []
        for key, title in (("direct", "Direct · travel to your destination"),
                           ("detour", "Detour · add a quick sweep along the way"),
                           ("max", "Max · cover the streets in the selected squares")):
            page.style_buttons[key].click()
            deadline = time.monotonic() + 30
            while page.pending or page._soon.isActive():
                if time.monotonic() >= deadline:
                    raise RuntimeError("Demo route did not finish")
                pump(.05)
            if not page.result:
                raise RuntimeError("Demo route unavailable")
            page._fit(page.points)
            for _ in range(15):
                pump(.2)
                frames.append(frame(title))
        save("plan-tour", frames)
    finally:
        window.hide()
        ctl.close()


if __name__ == "__main__":
    main()
