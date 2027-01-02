"""Render the Time and place pictures in docs/ from an isolated fictional archive."""
from datetime import datetime, timezone
import os
from pathlib import Path
import random
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo_environment import isolate, load_fonts

HEADER = "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n"
NAMES = ("Sample AirPods Pro", "Sample Beats Studio Buds", "Sample iPhone 16", "Sample Galaxy Watch", "Sample Beats Pill",
         "Field sensor", "Sample Tile", "Sample Pixel Buds", "Sample Keyboard", "Sample Speaker")


def write_archive(logs, drives=8):
    """Eight drives around a made-up town. Some devices stay where they are, some are met again elsewhere."""
    rng = random.Random(4)
    logs.mkdir(parents=True, exist_ok=True)
    wifi = [(40.003 + rng.random() * .008, -83.008 + rng.random() * .01) for _ in range(90)]
    for drive in range(1, drives + 1):
        rows, hour = [], 13 + drive % 5
        for step in range(60):
            turn = min(step, 30) / 30, max(0, step - 30) / 30
            lat = 40.0035 + turn[0] * .006 + (drive % 3) * .0004
            lon = -83.0065 + turn[1] * .008 + (drive % 2) * .0003
            stamp = "2026-12-%02d %02d:%02d:%02d" % (drive, hour, step // 2, step % 2 * 30)
            for n, (a, b) in enumerate(wifi):
                far = max(abs(a - lat), abs(b - lon))
                if far < .0011:
                    rows.append("20:11:22:33:55:%02X,Sample network %d,[WPA2-PSK-CCMP][ESS],%s,6,2437,%d,%.6f,%.6f,WIFI" %
                                (n, n + 1, stamp, -45 - int(far * 30000), lat, lon))
            for n, name in enumerate(NAMES):
                if (step + n * 7 + drive * (n % 3)) % 60 < 6:
                    rows.append("40:11:22:33:44:%02X,%s,[BLE],%s,0,2402,%d,%.6f,%.6f,BLE" %
                                (0x50 + n, name, stamp, -52 - (step * 7 + n * 5) % 35, lat, lon))
        path = logs / ("quartermaster_202612%02d-%02d0000.wigle.csv" % (drive, hour))
        path.write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
        saved = datetime(2026, 12, drive, hour, 31, tzinfo=timezone.utc).timestamp()
        os.utime(path, (saved, saved))


def main():
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="moments-render-") as folder:
        root = Path(folder)
        isolate(root)
        import qmdesk  # noqa: F401  establishes the engine import path
        from PySide6.QtWidgets import QApplication
        from quartermaster import config
        from qmdesk import offline, theme, tilemap
        from qmdesk.core import Controller
        from qmdesk.window import MainWindow
        from tests.mapfixture import make_town
        app = QApplication.instance() or QApplication([])
        load_fonts()
        app.setFont(theme.ui_font(10))
        app.setStyleSheet(theme.STYLE)
        app.setPalette(theme.qt_palette())
        write_archive(root / "logs")
        tiles = root / "maps" / "fictional-town.pmtiles"
        tiles.parent.mkdir()
        make_town(tiles, (-83.012, 39.998, -82.992, 40.016), maxzoom=15)
        tilemap.renderer().library = offline.Library(tiles.parent)
        tilemap.set_source("offline")
        window = MainWindow(Controller(cfg=dict(config.load(os.devnull), country="US"), root=root, demo=True), splash=False)
        window.resize(1280, 800)
        window.show()
        window.open_page("Device History")
        page = window.pages["Device History"]

        def wait(check, seconds=20):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                app.processEvents()
                if check():
                    break
                time.sleep(.005)
            else:
                raise RuntimeError("Nothing came back: " + page.status.text())
            settled = time.monotonic() + .6
            while time.monotonic() < settled:
                app.processEvents()
                time.sleep(.005)

        wait(lambda: page._started and not page._syncing)
        page.show_moment_tab(True)
        pane = page.moment
        wait(lambda: pane._newest and pane.map.overlays)
        window.grab().save(str(output / "time-and-place-start.png"))
        pane.choose_place(40.0095, -83.0050)
        wait(lambda: pane._answer and pane.stay_model.rows)
        window.grab().save(str(output / "time-and-place-any.png"))
        pane.choose_occasion(2)
        wait(lambda: pane._answer)
        pane.devices.selectRow(1)
        for name, width, height in (("1280x800", 1280, 800), ("960x600", 960, 600), ("800x480", 800, 480),
                                    ("720x720", 720, 720), ("600x960", 600, 960), ("480x800", 480, 800)):
            window.resize(width, height)
            wait(lambda: True)
            window.grab().save(str(output / ("time-and-place-%s.png" % name)))
        window.resize(1280, 800)
        pane.devices.selectRow(next(i for i, r in enumerate(pane.model.rows) if r["kind"] == "BLE"))
        pane.b_full.click()
        wait(lambda: page._record_total and page.visit_model.rows)
        page.visits.selectRow(1)
        wait(lambda: page._record)
        window.grab().save(str(output / "device-history-from-moment.png"))
        window.close()
        app.processEvents()


if __name__ == "__main__":
    main()
