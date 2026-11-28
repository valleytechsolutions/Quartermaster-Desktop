"""Entry point: `python3 -m qmdesk`, installed as `quartermaster-desktop`."""

import argparse
import os
import signal
import sys
import threading


def main(argv=None):
    parser = argparse.ArgumentParser(prog="quartermaster-desktop",
                                     description="Wardriving and counter-surveillance for Linux laptops and cyberdecks")
    parser.add_argument("--demo", action="store_true",
                        help="try the app with a made-up drive: no radios, GPS or uploads needed")
    parser.add_argument("--windowed", action="store_true", help="start in a window instead of full screen")
    parser.add_argument("--no-splash", action="store_true", help="skip the boot animation")
    parser.add_argument("--version", action="store_true", help="print the version, then exit")
    args = parser.parse_args(argv)

    from . import __version__
    if args.version:
        print(__version__)
        return 0
    os.umask(0o077)

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon

    from quartermaster import config, faults
    from quartermaster.engine import DEFAULT_ROOT

    from . import theme
    from .boot import ASSETS
    from .core import Controller, demo_root
    from .window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Quartermaster Desktop")
    app.setDesktopFileName("quartermaster-desktop")
    app.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)

    stopped = threading.Event()
    if args.demo:
        from .settingspage import EVERYTHING
        cfg = config.load(os.devnull)
        cfg.update(EVERYTHING)
        ctl = Controller(cfg=cfg, root=demo_root(), demo=True)
    else:
        from quartermaster import hardware
        from quartermaster.gnss import GPS
        faults.path = DEFAULT_ROOT / "errors.log"
        first_run = not config.PATH.exists()
        cfg = config.load()
        if first_run:
            # A new desktop install watches for every kind of device; Settings can narrow it.
            from .settingspage import EVERYTHING
            cfg.update(EVERYTHING)
            config.save(cfg)
        if cfg.get("gps_source") == "/dev/ttyS0":
            cfg["gps_source"] = "auto"  # carried over from a CardputerZero's Cap / Grove port
        gps = GPS(cfg.get("gps_source", "auto"), candidates=lambda: hardware.gps_candidates(cardputer=False),
                  power=False)
        threading.Thread(target=gps.run, args=(stopped,), daemon=True, name="gps").start()
        ctl = Controller(cfg=cfg, gps=gps, root=DEFAULT_ROOT)
    ctl.start()

    window = MainWindow(ctl, splash=not args.no_splash)
    if args.windowed:
        window.resize(1280, 800)
        window.show()
    else:
        window.showFullScreen()
    # Ctrl+C in the terminal closes the window properly, so a running wardrive saves its log.
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    try:
        return app.exec()
    finally:
        stopped.set()


if __name__ == "__main__":
    raise SystemExit(main())
