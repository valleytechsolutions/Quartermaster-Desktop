#!/usr/bin/env python3
"""Every page, and every tab of the ADS-B page, in every theme, from the demo with no radios and no network, to check
the themes and for the wiki.

    QT_QPA_PLATFORM=offscreen python3 tools/themeshots.py [folder] [theme ...] [--size 960x600 ...]

Each theme runs in a process of its own, because a theme goes on before the pages are built. The pictures land in
<folder>/<theme>/<page>-<width>x<height>.png. For every theme but the original, it also counts the pixels that are
still in the original theme's own background and accent colours, which would mean a colour that missed the theme
(more than LEAK_SLACK on a page fails).
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
# The original theme's surfaces and accent: in another theme none of these should be left on screen.
LEAK_SLACK = 40   # a few pixels can match by chance where two colours blend at an edge
ORIGINAL = ("#0b0d12", "#12151c", "#181c25", "#232836", "#f5b301", "#151a22", "#2a2208", "#141821", "#0e1118")


def leaks(image, theme_name):
    """How many pixels are in the original theme's own colours, when another theme is on."""
    from qmdesk import theme
    if theme_name == theme.DEFAULT:
        return 0
    own = {theme.palette(theme_name)[k].lower() for k in theme.TOKENS if k in theme.palette(theme_name)}
    wanted = {int(c[1:], 16) for c in ORIGINAL if c not in own}
    import numpy
    from PySide6.QtGui import QImage
    img = image.convertToFormat(QImage.Format.Format_RGB32)
    ptr = img.constBits()
    data = numpy.frombuffer(ptr, dtype=numpy.uint32, count=img.width() * img.height()) & 0xFFFFFF
    return int(numpy.isin(data, numpy.array(sorted(wanted), dtype=numpy.uint32)).sum())


def one(out, sizes):
    from demo_environment import isolate, load_fonts
    work = Path(tempfile.mkdtemp(prefix="qmdesk-themes-"))
    isolate(work)
    sys.path[:0] = [str(HERE), str(HERE / "tests")]
    from PySide6.QtWidgets import QApplication

    import qmdesk  # noqa: F401
    assert qmdesk.__version__
    from qmdesk import theme
    name = theme.apply_saved()
    from quartermaster import config
    from mapfixture import make_town
    from qmdesk import offline, tilemap
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow

    folder = Path(out) / name
    folder.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    load_fonts()
    theme.load_fonts()
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)
    app.setPalette(theme.qt_palette())
    ctl = Controller(cfg=config.load(os.devnull), root=work / "data", demo=True)
    w = MainWindow(ctl, splash=False)
    w.setMinimumSize(400, 400)   # portrait pictures too
    w.resize(*sizes[0])
    w.show()

    def run(seconds):
        end = time.time() + seconds
        while time.time() < end:
            t = time.time()
            while time.time() - t < 0.4:
                app.processEvents()
                time.sleep(0.02)
            ctl.tick()
            w.refresh()

    run(1.0)
    fix = ctl.gps_fix()
    make_town(work / "town.pmtiles", offline.area_around(fix["latitude"], fix["longitude"], 4), maxzoom=14)
    (work / "maps").mkdir()
    os.replace(work / "town.pmtiles", work / "maps" / "Town.pmtiles")
    tilemap.renderer().library = offline.Library(work / "maps")
    tilemap.set_source("offline")
    w.pages["Recon"].toggle()
    ctl.start_wardrive()
    w.open_page("Wardrive")
    run(20)
    items = w.pages["Recon"].radar.items
    if items:
        w._hunt_from_radar(([i for i in items if i.get("flagged")] or items)[0])
        run(2)
        w.pages["Foxhunt"].geiger.stop()
    w.pages["Aircraft"].toggle()
    run(3)
    ctl.stop_wardrive()
    run(2)
    if w.summary is not None:
        w.summary.close()
    w.pages["Analyze"].load_now()
    w.pages["Stick"].check()            # the ADS-B page's own tabs, with something on each
    run(5)
    w.pages["Spectrum"].start()
    run(4)
    from qmdesk import sdrpage
    names = [p for p in w.pages if p != sdrpage.NAME] + [tab for tab, _cls in sdrpage.TABS]
    total = 0
    for size in sizes:
        w.resize(*size)
        run(0.8)
        for page in names:                # every page in the side bar, new ones included, and every ADS-B tab
            w.open_page(page)
            run(0.8)
            image = w.grab().toImage()
            n = leaks(image, name)
            total += n if n > LEAK_SLACK else 0
            path = folder / ("%s-%dx%d.png" % (page.lower(), size[0], size[1]))
            image.save(str(path))
            print("%-9s %-9s %dx%d  original colours left: %d" % (name, page, size[0], size[1], n), flush=True)
    card = w.pages["Settings"].appearance
    card.grab().save(str(folder / ("appearance-%dx%d.png" % (card.width(), card.height()))))
    ctl.close()
    return 1 if total > 0 else 0


def main(argv):
    sizes, names, out, i = [], [], None, 0
    while i < len(argv):
        if argv[i] == "--size":
            sizes.append(tuple(int(v) for v in argv[i + 1].split("x")))
            i += 2
            continue
        if out is None and not argv[i].isalpha():
            out = argv[i]
        else:
            names.append(argv[i])
        i += 1
    out = out or str(HERE / "docs" / "screenshots" / "themes")
    sizes = sizes or [(960, 600), (600, 960)]
    if os.environ.get("QMDESK_THEME"):
        return one(out, sizes)
    sys.path.insert(0, str(HERE))
    from qmdesk import theme
    failed = []
    for name in names or theme.ORDER:
        env = dict(os.environ, QMDESK_THEME=name, QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"))
        args = [sys.executable, __file__, out] + sum((["--size", "%dx%d" % s] for s in sizes), [])
        if subprocess.call(args, env=env) != 0:
            failed.append(name)
    print("all themes clean" if not failed else "colours left over in: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
