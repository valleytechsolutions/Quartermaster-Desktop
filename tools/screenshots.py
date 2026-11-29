#!/usr/bin/env python3
"""Pictures of every page for the README and the wiki, taken from the demo with no radios and no network.

    QT_QPA_PLATFORM=offscreen python3 tools/screenshots.py [docs/screenshots]

The map is a made-up town drawn by the offline map renderer, so the pictures never depend on a tile server.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "tests")]

from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import qmdesk  # noqa: E402,F401
from quartermaster import config  # noqa: E402

from mapfixture import make_town  # noqa: E402
from qmdesk import offline, theme, tilemap  # noqa: E402
from qmdesk.boot import BootScreen  # noqa: E402
from qmdesk.core import Controller  # noqa: E402
from qmdesk.window import MainWindow  # noqa: E402

SIZE = (1280, 800)


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "docs" / "screenshots")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="qmdesk-shots-"))
    os.environ["QMDESK_OFFLINE"] = "1"
    app = QApplication([])
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)

    boot = BootScreen()
    boot.resize(*SIZE)
    image = QImage(*SIZE, QImage.Format.Format_ARGB32)
    p = QPainter(image)
    boot.render_frame(p, 0.86)
    p.end()
    image.save(str(out / "boot.png"))

    ctl = Controller(cfg=config.load(os.devnull), root=work / "data", demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*SIZE)
    w.show()

    def run(seconds):
        end = time.time() + seconds
        while time.time() < end:
            t = time.time()
            while time.time() - t < 0.5:
                app.processEvents()
                time.sleep(0.02)
            ctl.tick()
            w.refresh()

    def shot(page, name=None):
        w.open_page(page)
        run(1.0)
        w.grab().save(str(out / ("%s.png" % (name or page.lower()))))
        print("saved", name or page.lower())

    run(1.5)
    fix = ctl.gps_fix()
    lat, lon = fix["latitude"], fix["longitude"]
    make_town(work / "town.pmtiles", offline.area_around(lat, lon, 4), maxzoom=14)
    (work / "maps").mkdir()
    os.replace(work / "town.pmtiles", work / "maps" / "Town.pmtiles")
    tilemap.renderer().library = offline.Library(work / "maps")
    tilemap.set_source("offline")

    w.open_page("Recon")
    w.pages["Recon"].toggle()
    run(14)
    shot("Recon")
    items = w.pages["Recon"].radar.items
    flagged = [i for i in items if i.get("flagged")] or items
    if flagged:
        w._hunt_from_radar(flagged[0])
        run(12)
        shot("Foxhunt")
        w.pages["Foxhunt"].geiger.stop()
    if ctl.recon_running:
        w.pages["Recon"].toggle()

    w.open_page("Aircraft")
    w.pages["Aircraft"].toggle()
    run(6)
    w.pages["Aircraft"]._picked(1, 0)
    shot("Aircraft")
    w.pages["Aircraft"].toggle()

    route = [(lat, lon), (lat, lon + 0.006), (lat + 0.004, lon + 0.006), (lat + 0.004, lon - 0.004),
             (lat - 0.003, lon - 0.004)]
    page = w.pages["Plan"]
    w.open_page("Plan")
    for a, b in route:
        page._add(a, b)
        page.join()
        run(0.2)
    page.name.setText("Downtown loop")
    page._save()
    page._use()
    page.map.fit(page.plan.points)
    shot("Plan")

    ctl.start_wardrive()
    w.open_page("Wardrive")
    run(28)
    shot("Wardrive")
    ctl.stop_wardrive()
    # Turn-by-turn: the demo car drives the plan.
    page._drive()
    ctl.start_wardrive()
    run(26)
    w.pages["Wardrive"].map.zoom = 17
    shot("Wardrive", "guidance")
    ctl.stop_guidance()
    ctl.stop_wardrive()
    # An area planned street by street.
    w.open_page("Plan")
    page._clear()
    page._mode(1)
    page._area_click(lat + 0.002, lon)
    page._area_size(800.0)
    page._cover()
    page.join()
    run(0.5)
    shot("Plan", "plan-area")
    run(2)
    for name in ("Logs", "Uploads", "Hardware", "Nodes", "Settings", "About"):
        shot(name)
    ctl.close()
    print("pictures in", out)


if __name__ == "__main__":
    main()
