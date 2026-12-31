"""The Offline maps card in Settings: where map pictures come from, a one-click region download, and the map files
on this computer."""

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QProgressBar, QWidget)

from . import maplibre, offline, theme, tilemap
from .widgets import button, card, fmt_size, label, stack

SOURCES = (("auto", "Offline files first, then online"), ("offline", "Offline files and cache only"),
           ("online", "Online only"))
AREAS = ((5, "Around me, 5 km"), (10, "Around me, 10 km"), (25, "Around me, 25 km"), (50, "Around me, 50 km"),
         (100, "Around me, 100 km"), (250, "Around me, 250 km"),
         ("view", "What the Wardrive map shows"))
ENGINES = (("builtin", "Built in: lightest, best on small computers"),
           ("maplibre", "MapLibre + OpenFreeMap"))
DETAIL = ((15, "Streets and buildings"), (14, "Streets only, smaller file"), (11, "Main roads and towns, for aircraft"))
BYTES_PER_TILE = 9000    # a rough average for a mix of town and country
MAX_TILES = 90000


def tile_count(bbox, maxzoom):
    total = 0
    for z in range(maxzoom + 1):
        x0, y0, x1, y1 = offline.tile_range(offline.grow(bbox, 4.0) if z <= offline.LOW_ZOOM else bbox, z)
        total += (x1 - x0 + 1) * (y1 - y0 + 1)
    return total


def combo(items, width=230):
    box = QComboBox()
    box.setMinimumWidth(width)
    for _, text in items:
        box.addItem(text)
    box.values = [value for value, _ in items]
    return box


class MapsCard(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.job = None
        self._note_until = 0.0
        self._watch = QTimer(self)      # follows a download also while Settings is not the page on screen
        self._watch.setInterval(500)
        self._watch.timeout.connect(self.refresh)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        box, g = card(QGridLayout, spacing=10)
        outer.addWidget(box)
        g.setColumnStretch(1, 1)
        g.addWidget(label("OFFLINE MAPS", "section", 9.5), 0, 0, 1, 3)

        g.addWidget(label("Map source", None, 10.5, QFont.Weight.DemiBold), 1, 0)
        g.addWidget(label("OpenFreeMap supplies the online OpenStreetMap map. Viewed vector tiles are cached "
                          "on this computer, up to 600 MB; older cached tiles can be removed. Download an "
                          "area below to keep a saved region. Offline files and cache only makes no new map requests.",
                          "help", 9, wrap=True), 1, 1)
        self.source = combo(SOURCES)
        mode = ctl.prefs.get("map_source") or "auto"
        self.source.setCurrentIndex(self.source.values.index(mode) if mode in self.source.values else 0)
        self.source.currentIndexChanged.connect(self._source)
        g.addWidget(self.source, 1, 2)

        g.addWidget(label("Download maps", None, 10.5, QFont.Weight.DemiBold), 2, 0)
        g.addWidget(label("Saves the streets of an area from OpenStreetMap so the maps work with no connection. "
                          "Only that area is fetched, from the free Protomaps builds, and kept as one file "
                          "across restarts, separate from the browsing cache.",
                          "help", 9, wrap=True), 2, 1)
        form = QHBoxLayout()
        self.form = form
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name, like Home or Denver")
        self.name.setMinimumWidth(170)
        form.addWidget(self.name)
        self.area = combo(AREAS, 200)
        self.area.setCurrentIndex(1)
        self.detail = combo(DETAIL, 190)
        form.addWidget(self.area)
        form.addWidget(self.detail)
        self.area.currentIndexChanged.connect(lambda _i: self._estimate())
        self.detail.currentIndexChanged.connect(lambda _i: self._estimate())
        self.b_get = button("Download", "primary", self._download)
        form.addWidget(self.b_get)
        holder = QWidget()
        holder.setLayout(form)
        g.addWidget(holder, 3, 1, 1, 2)
        row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setVisible(False)
        row.addWidget(self.progress, 1)
        self.status = label("", "muted", 9.5)
        row.addWidget(self.status)
        self.b_cancel = button("Cancel", "danger", self._cancel)
        self.b_cancel.setVisible(False)
        row.addWidget(self.b_cancel)
        holder = QWidget()
        holder.setLayout(row)
        g.addWidget(holder, 4, 1, 1, 2)

        g.addWidget(label("Saved regions", None, 10.5, QFont.Weight.DemiBold), 5, 0)
        self.files = QListWidget()
        self.files.setMaximumHeight(130)
        g.addWidget(self.files, 5, 1)
        side = QHBoxLayout()
        side.addWidget(button("Add a file…", None, self._add))
        side.addWidget(button("Open folder", None, self._folder))
        side.addWidget(button("Delete", "danger", self._delete))
        holder = QWidget()
        holder.setLayout(side)
        g.addWidget(holder, 6, 1, 1, 2)

        g.addWidget(label("Map engine", None, 10.5, QFont.Weight.DemiBold), 7, 0)
        g.addWidget(label("What draws the streets. The built-in engine needs nothing more. MapLibre with "
                          "OpenFreeMap uses WebGL and Qt's web engine, included in supported Windows packages "
                          "or installed separately when running from source. Both use the same offline maps, the same cached "
                          "WDGWars territory and the same pins.", "help", 9, wrap=True), 7, 1)
        self.engine = combo(ENGINES)
        chosen = ctl.prefs.get("map_engine") or "builtin"
        self.engine.setCurrentIndex(self.engine.values.index(chosen) if chosen in self.engine.values else 0)
        self.engine.currentIndexChanged.connect(self._engine)
        g.addWidget(self.engine, 7, 2)
        row = QHBoxLayout()
        self.engine_row = row
        self.engine_note = label("", "muted", 9.5, wrap=True)
        self.engine_note.setTextInteractionFlags(self.engine_note.textInteractionFlags() |
                                                 Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.engine_note, 1)
        self.b_install = button("Install MapLibre", "primary", self._install)
        self.b_restart = button("Restart now", "primary", self._restart)
        row.addWidget(self.b_install)
        row.addWidget(self.b_restart)
        holder = QWidget()
        holder.setLayout(row)
        g.addWidget(holder, 8, 1, 1, 2)
        self._installer = None
        self._engine_state()
        self._listed = None

    def fit(self, narrow):
        """A narrow screen puts the name, area, detail and Download under each other."""
        stack(self.form, narrow)
        stack(self.engine_row, narrow)

    # Where the area comes from
    def _bbox(self):
        choice = self.area.values[self.area.currentIndex()]
        window = self.window()
        if choice == "view":
            m = window.pages["Wardrive"].map if hasattr(window, "pages") else None
            if m is None:
                return None
            from PySide6.QtCore import QPointF
            north, west = m.to_latlon(QPointF(0, 0))
            south, east = m.to_latlon(QPointF(m.width(), m.height()))
            return (west, south, east, north)
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            here = (fix["latitude"], fix["longitude"])
        elif hasattr(window, "pages"):
            here = window.pages["Wardrive"].map.center
        else:
            return None
        return offline.area_around(here[0], here[1], choice)

    def _estimate(self):
        if self.job is not None and not self.job.state["finished"] or time.monotonic() < self._note_until:
            return
        bbox = self._bbox()
        if bbox is None:
            self.status.setText("")
            return
        n = tile_count(bbox, self.detail.values[self.detail.currentIndex()])
        self.status.setText("About %s tiles, roughly %s" % ("{:,}".format(n), fmt_size(n * BYTES_PER_TILE))
                            if n <= MAX_TILES else "That area is too big for one file. Pick a smaller one.")

    def busy(self):
        return self.job is not None and not self.job.state["finished"]

    def cancel(self):
        self._cancel()

    def _download(self):
        if self.busy():
            return
        bbox = self._bbox()
        if bbox is None:
            return self.window().toast("No position yet: wait for a GPS fix, or use the Wardrive map", theme.AMBER)
        maxzoom = self.detail.values[self.detail.currentIndex()]
        if tile_count(bbox, maxzoom) > MAX_TILES:
            return self.window().toast("That area is too big for one file. Pick a smaller one.", theme.AMBER)
        self.begin(self.name.text(), bbox, maxzoom)

    def begin(self, name, bbox, maxzoom):
        """Start saving an area, from here or from a map's Save this map sheet (mapsave.py)."""
        if self.busy() or tile_count(bbox, maxzoom) > MAX_TILES:
            return False
        name = name.strip() or time.strftime("Region %Y-%m-%d %H%M")
        self.job = offline.Download(name, bbox, maxzoom, folder=self._library().folder).start()
        # The WDGWars territory of the same region, so the Wars layer has it with no internet too.
        try:
            from . import wars
            west, south, east, north = bbox
            wars.for_controller(self.ctl).fetch_region((south, west, north, east))
        except Exception:
            pass
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.b_cancel.setVisible(True)
        self.b_get.setEnabled(False)
        self._watch.start()
        self.refresh()
        return True

    def _cancel(self):
        if self.job is not None:
            self.job.cancel.set()

    # Files
    def _library(self):
        return tilemap.renderer().library

    def _fill(self):
        lib = self._library()
        files = lib.scan()
        listed = [(str(f.path), f.size) for f in files] + sorted(lib.errors.items())
        if listed == self._listed:
            return
        self._listed = listed
        self.files.clear()
        for f in files:
            item = QListWidgetItem("%s   ·   %s   ·   %s, zoom %d to %d" % (
                f.path.stem, fmt_size(f.size), "streets" if f.vector else "pictures", f.minzoom, f.maxzoom))
            item.setData(256, str(f.path))
            self.files.addItem(item)
        for name, err in sorted(lib.errors.items()):
            item = QListWidgetItem("%s   ·   cannot be read: %s" % (name, err))
            item.setData(256, str(lib.folder / name))
            item.setForeground(QColor(theme.RED))
            self.files.addItem(item)
        if not files and not lib.errors:
            self.files.addItem("No saved regions yet. Download an area above, or add a .mbtiles or .pmtiles file. Browsed tiles use a separate cache.")

    def _changed_files(self):
        lib = self._library()
        lib.scan(force=True)
        tilemap.renderer().clear()
        maplibre.refresh_all()
        self._listed = None
        self._fill()

    def _add(self):
        from . import popups
        path, _ = popups.open_file(self, "Add a map file", str(Path.home()), "Map files (*.mbtiles *.pmtiles)")
        if not path:
            return
        lib = self._library()
        lib.folder.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(path, lib.folder / Path(path).name)
        except OSError as exc:
            return self.window().toast("Could not copy it: %s" % exc, theme.RED)
        self._changed_files()

    def _folder(self):
        lib = self._library()
        lib.folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(lib.folder)))

    def _delete(self):
        item = self.files.currentItem()
        path = item.data(256) if item is not None else None
        if not path:
            return
        lib = self._library()
        for f in lib.files:
            if str(f.path) == path:
                f.close()
        Path(path).unlink(missing_ok=True)
        self._changed_files()

    # The map engine
    def _engine_state(self, note=None):
        """What the engine row says and offers, from the choice, what is installed and what is running."""
        want = self.engine.values[self.engine.currentIndex()]
        running = maplibre.ENGINE["name"]
        installing = self._installer is not None
        ready = maplibre.available()
        unavailable = maplibre.install_unavailable()
        self.b_install.setVisible(want == "maplibre" and not ready and not installing and not unavailable)
        self.b_restart.setVisible(not installing and (want == "maplibre" and ready and running != "maplibre" or
                                                      want == "builtin" and running == "maplibre"))
        if note is None:
            if installing:
                note = "Installing MapLibre…"
            elif want == "maplibre" and not ready:
                note = unavailable or "MapLibre needs Qt's web engine, about 150 MB. Press Install MapLibre to add it."
            elif want == "maplibre" and maplibre.ENGINE["failed"]:
                note = "MapLibre could not start (%s), so the built-in engine is drawing." % maplibre.ENGINE["failed"]
            elif self.b_restart.isVisible():
                note = "The app restarts to change the engine."
            elif running == "maplibre":
                note = "MapLibre is drawing the maps."
            else:
                note = ""
        self.engine_note.setText(note)

    def _engine(self, index):
        want = self.engine.values[index]
        if want == "builtin" or maplibre.available():
            self.ctl.prefs.set("map_engine", want)
        self._engine_state()

    def _install(self):
        argv, words = maplibre.install_command()
        if argv is None:
            self._engine_state(words)
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.finished.connect(lambda code, _status: self._installed(proc, code))
        self._installer = proc
        self._engine_state()
        proc.start(argv[0], argv[1:])

    def _installed(self, proc, code):
        self._installer = None
        output = bytes(proc.readAll()).decode("utf-8", "replace").strip().splitlines()
        import importlib
        importlib.invalidate_caches()
        if code == 0 and maplibre.available():
            self.ctl.prefs.set("map_engine", "maplibre")
            self._engine_state("MapLibre is installed. Restart the app to use it.")
        else:
            last = output[-1] if output else "no output"
            self._engine_state("The install did not finish: %s" % last[:200])
        proc.deleteLater()

    def _restart(self):
        window = self.window()
        if hasattr(window, "reopen"):
            window.reopen()

    def _source(self, index):
        mode = self.source.values[index]
        self.ctl.prefs.set("map_source", mode)
        tilemap.set_source(mode)
        tilemap.renderer().clear()
        maplibre.refresh_all()

    def refresh(self):
        self._fill()
        job = self.job
        if job is None:
            self._estimate()
            return
        st = job.state
        if not st["finished"]:
            total = st["total"]
            self.progress.setRange(0, total or 0)
            self.progress.setValue(st["done"])
            self.status.setText("%s  %s" % (st["stage"], "%d of %d tiles · %s" % (st["done"], total, fmt_size(
                st["bytes"])) if total else ""))
            return
        self.job = None
        self._watch.stop()
        self._note_until = time.monotonic() + 30
        self.progress.setVisible(False)
        self.b_cancel.setVisible(False)
        self.b_get.setEnabled(True)
        if st["error"]:
            words = st["error"]
            if words != "Cancelled":
                words = "The download stopped: %s" % words
            self.status.setText(words)
            self.window().toast(words, theme.AMBER)
        else:
            self.status.setText("Saved %s (%s)" % (Path(st["path"]).name, fmt_size(Path(st["path"]).stat().st_size)))
            self.window().toast("Map saved. It works with no connection now.")
        self._changed_files()
