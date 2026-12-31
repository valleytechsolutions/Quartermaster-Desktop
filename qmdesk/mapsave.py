"""Save this map: a small sheet over any map that keeps the area it shows on this computer, so it is there with no
internet. It hands the download to the Offline maps card in Settings, which goes on with it when the sheet is closed."""

import math

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLineEdit, QProgressBar, QVBoxLayout

from . import offline
from .mapsettings import BYTES_PER_TILE, DETAIL, MAX_TILES, tile_count
from .widgets import button, fmt_size, label

EASY_TILES = 15000          # the finest detail that stays under this is picked at first: about 130 MB


def around(lat, lon, metres):
    """The box that holds a circle around a place, as (west, south, east, north)."""
    return offline.area_around(lat, lon, metres / 1000.0)


def shown_on(tile_map):
    """What a map shows, as (west, south, east, north)."""
    south, west, north, east = tile_map.geo_bounds()
    return max(-180.0, west), max(-85.0, south), min(180.0, east), min(85.0, north)


def details_for(bbox):
    """[(zoom, words, tiles)] of the details an area can be saved in, finest first."""
    return [(zoom, words, n) for zoom, words, n in ((z, w, tile_count(bbox, z)) for z, w in DETAIL) if n <= MAX_TILES]


def free_name(folder, name):
    """The name, with a number when a saved map has it already: saving another place never replaces the first."""
    trial, n = name, 2
    while name and (folder / (offline.safe_file(trial) + ".mbtiles")).exists():
        trial, n = "%s %d" % (name, n), n + 1
    return trial


def size_words(bbox):
    west, south, east, north = bbox
    k = math.cos(math.radians((south + north) / 2))
    return "%.0f × %.0f km" % (max(1, (east - west) * 111.32 * k), max(1, (north - south) * 111.32))


class SaveMap(QDialog):
    def __init__(self, maps, bbox, name="", parent=None):
        super().__init__(parent)
        self.maps, self.bbox = maps, bbox
        self.setWindowTitle("Save this map")
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(label("Keeps the streets of this area (%s) on this computer, so the maps work here with no "
                            "internet." % size_words(bbox), "help", 9.5, wrap=True))
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("Name, like Home or Denver")
        lay.addWidget(self.name)
        self.detail = QComboBox()
        self.choices = details_for(bbox)
        for zoom, words, n in self.choices:
            self.detail.addItem("%s  ·  about %s" % (words, fmt_size(n * BYTES_PER_TILE)), zoom)
        easy = next((i for i, c in enumerate(self.choices) if c[2] <= EASY_TILES), len(self.choices) - 1)
        self.detail.setCurrentIndex(easy)
        lay.addWidget(self.detail)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        lay.addWidget(self.progress)
        self.status = label("", "muted", 9.5, wrap=True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.b_close = button("Close", None, self.reject)
        self.b_go = button("Download", "primary", self.go)
        row.addWidget(self.b_close)
        row.addWidget(self.b_go)
        lay.addLayout(row)
        self.setMinimumWidth(300)
        self._mine = False
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.follow)
        self._timer.start()
        self.follow()

    def go(self):
        if self.maps.busy():
            self.maps.cancel()
        elif self.choices and self.maps.begin(self.name.text(), self.bbox, self.detail.currentData()):
            self._mine = True
        self.follow()

    def follow(self):
        """The download as it is now, also one started before."""
        busy = self.maps.busy()
        self.progress.setVisible(busy)
        self.name.setEnabled(not busy)
        self.detail.setEnabled(not busy)
        self.b_go.setText("Cancel" if busy else "Download")
        self.b_go.setEnabled(busy or bool(self.choices))
        if busy:
            total, done = self.maps.progress.maximum(), self.maps.progress.value()
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.status.setText(self.maps.status.text() + "\nYou can close this: it goes on by itself.")
        elif self._mine:
            self.status.setText(self.maps.status.text())
        elif not self.choices:
            self.status.setText("This area is too big for one file. Zoom in, then save it.")
        else:
            self.status.setText("Your saved maps are in Settings, under Offline maps.")


def open_for(widget, bbox, name=""):
    """The sheet over the window a map is in. Nothing where there is no Settings page to do the work."""
    from . import popups
    window = widget.window()
    settings = getattr(window, "pages", {}).get("Settings")
    if settings is None or not hasattr(settings, "maps"):
        return None
    sheet = SaveMap(settings.maps, bbox, free_name(settings.maps._library().folder, name), window)
    sheet.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    popups.show(sheet)
    return sheet
