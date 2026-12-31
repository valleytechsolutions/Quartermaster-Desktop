"""Render screenshots and a silent walkthrough from an isolated fictional archive."""
import io
from datetime import datetime
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo_environment import isolate, load_fonts


def main():
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="history-render-") as folder:
        root = Path(folder)
        isolate(root)
        import qmdesk  # noqa: F401  establishes the engine import path
        assert qmdesk.__version__
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QImage, QPainter
        from PIL import Image
        from quartermaster import config
        from qmdesk import offline, theme, tilemap
        from qmdesk.core import Controller
        from qmdesk.window import MainWindow, NAV, NavButton
        from tests.mapfixture import make_town
        app = QApplication.instance() or QApplication([])
        load_fonts()
        symbols = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "seguisym.ttf"
        if sys.platform == "win32" and symbols.is_file():
            QFontDatabase.addApplicationFont(str(symbols))
            coverage = QFontMetrics(NavButton.fonts("wide")[0])
            assert all(coverage.inFontUcs4(ord(glyph)) for _, glyph, _ in NAV), "Missing navigation symbol"
        app.setFont(theme.ui_font(10))
        app.setStyleSheet(theme.STYLE)
        app.setPalette(theme.qt_palette())
        logs = root / "logs"
        logs.mkdir()
        address = "20:11:22:33:44:55"
        header = "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n"
        for day in range(1, 9):
            rows = []
            for point in range(12):
                rows.append(f"{address},Field office guest,[WPA2-PSK-CCMP][ESS],2026-12-{day:02} 12:{point:02}:00,6,2437,{-50-point},"
                            f"{40.003+point*.0001+day*.0004},{-83.006+point*.0002},WIFI")
            for i in range(7):
                rows.append(f"20:11:22:33:55:{i:02X},Local network {i+1},[ESS],2026-12-{day:02} 12:00:00,1,2412,-68,40.003,-83.006,WIFI")
            for suffix, name in (("55", "Sample AirPods Pro"), ("56", "Sample Beats Studio Buds"),
                                 ("57", "Sample iPhone 16"), ("58", "Sample Galaxy Watch"),
                                 ("59", "Sample Beats Pill"), ("5A", "Field sensor")):
                rows.append(f"40:11:22:33:44:{suffix},{name},[BLE],2026-12-{day:02} 12:00:00,0,2402,-70,"
                            f"{40.003+day*.0004},{-83.006+day*.0002},BLE")
            source = logs / f"quartermaster_2026-12-{day:02}-field-route.wigle.csv"
            source.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
            stamp = datetime.fromisoformat(f"2026-12-{day:02}T12:12:00+00:00").timestamp()
            os.utime(source, (stamp, stamp))
        ctl = Controller(cfg=config.load(os.devnull), root=root, demo=True)
        window = MainWindow(ctl, splash=False)
        window.resize(1280, 800)
        window.show()
        window.device_history([source], "WIFI", address)
        page = window.pages["Device History"]
        tiles = root / "maps" / "fictional-town.pmtiles"
        tiles.parent.mkdir()
        make_town(tiles, (-83.012, 39.998, -82.994, 40.014), maxzoom=15)
        tilemap.renderer().library = offline.Library(tiles.parent)
        tilemap.set_source("offline")

        def wait(check=lambda: False, seconds=1):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                app.processEvents()
                if check():
                    return True
                time.sleep(.005)
            return bool(check())

        def ready(check, message, seconds=15):
            if not wait(check, seconds):
                raise RuntimeError(message + ": " + page.status.text())
            wait(seconds=.4)

        frames = []

        def frame(title):
            """A caption band surrounds the actual native window; UI pixels stay intact."""
            shot = window.grab().toImage()
            canvas = QImage(shot.width(), shot.height() + 56, QImage.Format.Format_RGB32)
            canvas.fill(QColor(theme.BG))
            painter = QPainter(canvas)
            painter.setPen(QColor(theme.TEXT))
            painter.setFont(theme.ui_font(14, QFont.Weight.Bold))
            painter.drawText(20, 35, title)
            painter.setPen(QColor(theme.GOLD))
            painter.setFont(theme.ui_font(9))
            painter.drawText(canvas.rect().adjusted(0, 0, -20, -(canvas.height() - 56)),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "SYNTHETIC LOCAL ARCHIVE")
            painter.drawImage(0, 56, shot)
            painter.end()
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            canvas.save(buffer, "PNG")
            frames.append(Image.open(io.BytesIO(bytes(data))).convert("RGB"))

        if not wait(lambda: page._record_total == 96 and not page._syncing, 20):
            raise RuntimeError(page.status.text() + f"; records={page._record_total}")
        for name, width, height in (("wide", 1280, 800), ("compact", 960, 600), ("narrow", 480, 800)):
            window.resize(width, height)
            wait(seconds=.8)
            target = output / f"device-history-{name}.png"
            assert window.grab().save(str(target))
            print(name, window.size().toTuple(), page.size().toTuple(), page.minimumSizeHint().toTuple(), flush=True)
        window.resize(1280, 800)
        page.open_source()
        analyzer = window.pages["Logs"].analyzer
        if not wait(lambda: analyzer.book is not None, 10):
            raise RuntimeError("Source drilldown did not open: " + page.status.text())
        wait(seconds=.8)
        assert window.grab().save(str(output / "device-history-source.png"))
        window.device_history((), "BLE", "40:11:22:33:44:55")
        if not wait(lambda: page._record_total == 8 and not page._syncing, 10):
            raise RuntimeError("Bluetooth archive history did not load")
        wait(seconds=.8)
        assert window.grab().save(str(output / "device-history-bluetooth.png"))
        window.device_history([source], "BLE", "40:11:22:33:44:55")
        page.device_type.setCurrentIndex(page.device_type.findData("headphones"))
        if not wait(lambda: page._record_total == 8 and page._device_total == 2 and not page._syncing, 10):
            raise RuntimeError("Typed selected-log discovery did not retain complete archive history")
        wait(seconds=.8)
        assert window.grab().save(str(output / "device-history-types.png"))

        # The walkthrough follows the same visible actions a user takes.
        window.open_page("Logs")
        log_page = window.pages["Logs"]
        log_page.show_list()
        log_page.log_search.setText("2026-12-08")
        ready(lambda: len(log_page._paths) == 1, "Log filename search did not settle")
        log_page.table.selectRow(0)
        log_page.log_search.setFocus()
        assert window.grab().save(str(output / "logs-history-search.png"))
        frame("01  Find a saved drive")
        log_page.b_history.click()
        ready(lambda: not page._syncing and page._device_total > 0, "Log discovery did not load")
        page.protocol.setCurrentIndex(page.protocol.findData("bluetooth"))
        if page.b_trail.isChecked():
            page.b_trail.click()
        page.device_type.setCurrentIndex(page.device_type.findData("headphones"))
        ready(lambda: page._device_total == 2 and not page._busy["devices"], "Headphone filter did not settle")
        assert window.grab().save(str(output / "device-history-discovery.png"))
        frame("02  Filter Bluetooth signals in that drive")
        page.search.setText("AirPods")
        page.b_search.click()
        ready(lambda: page._device_total == 1 and not page._busy["devices"], "Recorded-name search did not settle")
        frame("03  Search the recorded name or address")
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        ready(lambda: page._record_total == 8 and not page._busy["history"], "Complete history did not load")
        assert window.grab().save(str(output / "device-history-encounters.png"))
        frame("04  Open every saved encounter for that identifier")
        page.records.setCurrentIndex(page.record_model.index(6, 0))
        wait(seconds=.4)
        frame("05  Select an earlier time, place and source")
        page.b_source.click()
        ready(lambda: window.pages["Logs"].stack.currentIndex() == 1 and
              window.pages["Logs"].analyzer.book is not None, "Earlier source did not open")
        frame("06  Verify and open the original source log")
        palette_frames = [item.convert("P", palette=Image.Palette.ADAPTIVE, colors=256,
                                       dither=Image.Dither.NONE) for item in frames]
        palette_frames[0].save(output / "device-history-tour.gif", save_all=True,
                               append_images=palette_frames[1:], duration=[2600, 2600, 2400, 3400, 3400, 3000],
                               loop=0, optimize=True, disposal=2)
        print("walkthrough", len(frames), "frames", (output / "device-history-tour.gif").stat().st_size, "bytes", flush=True)
        window.close()
        app.processEvents()


if __name__ == "__main__":
    main()
