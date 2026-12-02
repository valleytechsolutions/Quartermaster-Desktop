"""Entry point: `python3 -m qmdesk`, installed as `quartermaster-desktop`."""

import argparse
import os
from pathlib import Path
import signal
import sys
import threading


DEFAULTS_VERSION = 6   # raised when the desktop defaults change, so an existing install takes the new ones once


def main(argv=None):
    parser = argparse.ArgumentParser(prog="quartermaster-desktop",
                                     description="Wardriving and counter-surveillance for Linux laptops and cyberdecks")
    parser.add_argument("--check", action="store_true", help="check that everything it needs loads, then exit")
    parser.add_argument("--windowed", action="store_true", help="start in a window instead of full screen")
    parser.add_argument("--no-splash", action="store_true", help="skip the boot animation")
    parser.add_argument("--version", action="store_true", help="print the version, then exit")
    parser.add_argument("--export", nargs="+", metavar="LOG", help="export WiGLE logs as one drive, then exit")
    parser.add_argument("--format", choices=("kml", "gpx", "geojson"), default="kml",
                        help="the export format: kml (Google Earth), gpx (GPS track) or geojson (default kml)")
    parser.add_argument("--out", metavar="FILE", help="where the export goes (default: next to the first log)")
    # Used when the app reopens itself in a new theme: back on the same page, at the same size.
    parser.add_argument("--page", default="", help=argparse.SUPPRESS)
    parser.add_argument("--geometry", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    from . import __version__
    if args.version:
        print(__version__)
        return 0
    if args.check:
        return check()
    if args.export:
        os.umask(0o077)     # an export holds where you drove: for your user only, as the app's own files are
        return export(args.export, args.format, args.out)
    os.umask(0o077)

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon

    from quartermaster import config, faults
    from quartermaster.engine import DEFAULT_ROOT

    # The theme goes on before any page is made, so every page is built in its colours.
    from . import theme
    theme.apply_saved()
    from .boot import ASSETS
    from .core import Controller
    from .window import MainWindow

    # Qt's web engine, for the optional MapLibre map engine, has to be loaded before the QApplication is made.
    from . import maplibre
    from .prefs import Prefs
    maplibre.prepare(Prefs())

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Quartermaster Desktop")
    app.setDesktopFileName("quartermaster-desktop")
    app.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)
    app.setPalette(theme.qt_palette())

    stopped = threading.Event()
    from quartermaster import hardware
    from quartermaster.gnss import GPS
    faults.path = DEFAULT_ROOT / "errors.log"
    cfg = config.load()
    # The first time the desktop app runs (and once after an update that changes them), it starts on its own
    # defaults: every adapter on every band through the radio helper with Deep scan (Maximum coverage), and every
    # kind of device watched for, each with its alert sound. Settings can change any of it later.
    from .prefs import PATH as PREFS_PATH
    marker = Path(PREFS_PATH).parent / "defaults-applied"
    try:
        applied = int(marker.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        applied = 0
    if applied < DEFAULTS_VERSION:
        from .settingspage import upgrade
        cfg.update(upgrade(cfg, applied))
        config.save(cfg)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("%d %s\n" % (DEFAULTS_VERSION, __version__))
    if cfg.get("gps_source") == "/dev/ttyS0":
        cfg["gps_source"] = "auto"  # carried over from a CardputerZero's Cap / Grove port
    gps = GPS(cfg.get("gps_source", "auto"), candidates=lambda: hardware.gps_candidates(cardputer=False),
              power=False)
    threading.Thread(target=gps.run, args=(stopped,), daemon=True, name="gps").start()
    ctl = Controller(cfg=cfg, gps=gps, root=DEFAULT_ROOT)
    ctl.start()

    window = MainWindow(ctl, splash=not args.no_splash)
    if args.page in window.pages:
        window.open_page(args.page)
    if args.windowed:
        try:
            x, y, w, h = (int(v) for v in args.geometry.split(","))
            room = window.normal_size()     # a small screen (the HackberryPi's 720 x 720) holds no bigger window
            window.setGeometry(x, y, min(max(w, 960), room[0]), min(max(h, 600), room[1]))
        except ValueError:
            window.resize(*window.normal_size())
        window.show()
    else:
        window.showFullScreen()
    # Ctrl+C in the terminal closes the window properly, so a running wardrive saves its log.
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    try:
        code = app.exec()
    finally:
        stopped.set()
    if window.reopen_args is not None:
        # A new theme: the window has closed properly (a scan saved its log), so the app starts again in it.
        os.chdir(str(Path(__file__).resolve().parent.parent))
        os.execv(sys.executable, [sys.executable, "-m", "qmdesk"] + window.reopen_args)
    return code


def export(paths, fmt, out=None):
    """Export logs from the command line, as Kismet's log tools do: no window needed."""
    from quartermaster.engine import DEFAULT_ROOT
    from . import enginefit, exports
    enginefit.apply()
    paths = [Path(p).expanduser() for p in paths]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        print("Not found: %s" % ", ".join(missing))
        return 2
    target = Path(out).expanduser() if out else paths[0].with_name(exports.default_name(paths, fmt))
    try:
        done = exports.export(paths, fmt, target, root=DEFAULT_ROOT)
    except (OSError, ValueError) as exc:
        print("Export failed: %s" % exc)
        return 1
    print("Wrote %s: %d Wi-Fi networks, %d Bluetooth devices, %d alerts, %d route points." % (
        done["path"], done["wifi"], done["bluetooth"], done["alerts"], done["route"]))
    return 0


def check():
    """Loads the window toolkit, the engine and every page, as the installer's last step."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        import importlib
        from PySide6.QtWidgets import QApplication
        import quartermaster
        for name in ("quartermaster.config", "quartermaster.engine", "quartermaster.hardware", "quartermaster.recon",
                     "quartermaster.uploads", "quartermaster.nodes", "quartermaster.flasher"):
            importlib.import_module(name)
        for name in ("core", "devices", "foxhunt", "hwpages", "locate", "mapsettings", "offline", "pages", "plans",
                     "reconpage", "sensorspage", "settingspage", "skypage", "tilemap", "vector", "wardrive", "window",
                     "exports", "wids", "deskwatch", "sensors"):
            importlib.import_module("qmdesk." + name)
        app = QApplication.instance() or QApplication([])
        app.processEvents()
    except Exception as exc:  # report anything, in words, to the installer
        print("Quartermaster Desktop cannot start: %s: %s" % (type(exc).__name__, exc))
        return 1
    import shutil
    from . import __version__
    for tool, need in (("iw", "Wi-Fi scanning"), ("nmcli", "Wi-Fi scanning through NetworkManager"),
                       ("aplay", "alert sounds"), ("bluetoothctl", "Bluetooth"),
                       ("rtl_433", "the Sensors tab (tyre sensors, weather stations, meters)")):
        if not shutil.which(tool):
            print("Warning: %s is missing, which %s needs." % (tool, need))
    print("Quartermaster Desktop %s and the Quartermaster %s engine load." % (__version__,
                                                                              getattr(quartermaster, "__version__", "")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
