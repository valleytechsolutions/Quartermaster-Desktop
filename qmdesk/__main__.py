"""Entry point: `python3 -m qmdesk`, installed as `quartermaster-desktop`."""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading


DEFAULTS_VERSION = 7   # raised when the desktop defaults change, so an existing install takes the new ones once


def main(argv=None):
    parser = argparse.ArgumentParser(prog="quartermaster-desktop",
                                     description="Quartermaster wardriving and counter-surveillance")
    parser.add_argument("--check", action="store_true", help="check that everything it needs loads, then exit")
    parser.add_argument("--check-maplibre", action="store_true", help="check the optional map renderer without network or radios")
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
    parser.add_argument("--sdr-list", metavar="LIBRARY", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.check_maplibre:
        from . import webenginecheck
        return webenginecheck.run(args.out)

    if args.sdr_list:
        from . import rtl_inventory
        return rtl_inventory.main(args.sdr_list, args.out)

    from . import WINDOWS, __version__
    if args.version:
        print(__version__)
        return 0
    if args.check:
        return check()
    if not WINDOWS:
        os.umask(0o077)
    if args.export:
        return export(args.export, args.format, args.out)

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon

    from quartermaster import config, faults
    from quartermaster.engine import DEFAULT_ROOT
    from . import uistalls
    uistalls.start_crash_trace(DEFAULT_ROOT)

    # The theme goes on before any page is made, so every page is built in its colours.
    from . import theme
    theme.apply_saved()
    from .boot import ASSETS
    from .core import Controller
    from .window import MainWindow

    # Qt's web engine, for the optional MapLibre map engine, has to be loaded before the QApplication is made.
    from . import maplibre
    from .prefs import Prefs
    prefs = Prefs()
    maplibre.prepare(prefs)

    app = QApplication(sys.argv[:1])
    from . import qtgc
    qtgc.install(app)
    app.setApplicationName("Quartermaster Desktop")
    if not WINDOWS:
        app.setDesktopFileName("quartermaster-desktop")
    app.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
    theme.load_fonts()
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)
    app.setPalette(theme.qt_palette())
    # The handheld edition (a HackberryPi CM5, a uConsole, or turned on in Settings): set before any window is built.
    from . import edition
    screen = app.primaryScreen()
    size = screen.size() if screen is not None else None
    edition.start(prefs, (size.width(), size.height()) if size is not None else None)

    stopped = threading.Event()
    from quartermaster import hardware
    from .rtkgps import GPS
    from . import rtkconfig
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
    if cfg.get("gps_source") == "/dev/ttyS0" and edition.device_name() != edition.UCONSOLE:
        cfg["gps_source"] = "auto"  # carried over from a CardputerZero's Cap / Grove port (a uConsole board's GPS may be there)
    gps = GPS(cfg.get("gps_source", "auto"), candidates=lambda: hardware.gps_candidates(cardputer=False),
              power=False, corrections=rtkconfig.load())
    gps_worker = threading.Thread(target=gps.run, args=(stopped,), daemon=True, name="gps")
    gps_worker.start()
    ctl = Controller(cfg=cfg, gps=gps, root=DEFAULT_ROOT)
    ctl.start()

    trace = uistalls.start(DEFAULT_ROOT)
    window = MainWindow(ctl, splash=not args.no_splash)
    if args.page in window.pages:
        window.open_page(args.page)
    if args.windowed or WINDOWS:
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
        gps_worker.join(7)
        if trace is not None:
            trace.stop()
    if window.reopen_args is not None:
        # A new theme or, on Windows, a new version: the window has closed properly (a scan saved its log), so the
        # app starts again in it.
        frozen = getattr(sys, "frozen", False)
        command = [sys.executable] if frozen else [sys.executable, "-m", "qmdesk"]
        command.extend(window.reopen_args)
        folder = Path(sys.executable).parent if frozen else Path(__file__).resolve().parent.parent
        if WINDOWS:
            from .winupdate import environment
            env = environment() if frozen else None
            if window.reopen_exe is not None:
                try:
                    subprocess.Popen([str(window.reopen_exe)] + window.reopen_args, cwd=window.reopen_exe.parent, env=env)
                    return code
                except OSError:
                    pass                # the version that was running still works: open that one again
            subprocess.Popen(command, cwd=folder, env=env)
        else:
            os.chdir(folder)
            os.execv(sys.executable, command)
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
    from . import WINDOWS, __version__
    if WINDOWS:
        from quartermaster.winwifi import Wlan
        try:
            Wlan()
            from winrt.windows.devices.bluetooth.advertisement import BluetoothLEAdvertisementWatcher
            watcher = BluetoothLEAdvertisementWatcher()
            token = watcher.add_received(lambda *_: None)
            watcher.remove_received(token)
        except (AttributeError, ImportError, OSError) as exc:
            print("Quartermaster Desktop cannot load Windows radio support: %s" % exc)
            return 1
    else:
        import shutil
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
