"""The frequency list of the Waterfall tab, and what each part of the air is used for.

Bookmarks are kept in one JSON file. SDR++ keeps its own in a frequency manager file, which can be read and written
here, so a list made there carries over. No Qt here."""

import json
import math
from pathlib import Path

from . import dsp

# (from MHz, to MHz, name, the mode it is mostly heard in or None, kind). United States allocations, rounded.
BANDS = (
    (0.53, 1.7, "AM broadcast", "am", "broadcast"), (1.8, 2.0, "160 m ham", "lsb", "ham"),
    (3.5, 4.0, "80 m ham", "lsb", "ham"), (7.0, 7.3, "40 m ham", "lsb", "ham"), (10.1, 10.15, "30 m ham", "cw", "ham"),
    (14.0, 14.35, "20 m ham", "usb", "ham"), (18.068, 18.168, "17 m ham", "usb", "ham"),
    (21.0, 21.45, "15 m ham", "usb", "ham"), (24.89, 24.99, "12 m ham", "usb", "ham"),
    (26.965, 27.405, "CB radio", "am", "public"), (28.0, 29.7, "10 m ham", "usb", "ham"),
    (50.0, 54.0, "6 m ham", "fm", "ham"), (54.0, 72.0, "TV 2-4", None, "broadcast"),
    (76.0, 88.0, "TV 5-6", None, "broadcast"), (88.0, 108.0, "FM radio", "wbfm", "broadcast"),
    (108.0, 118.0, "Air navigation", "am", "air"), (118.0, 137.0, "Airband", "am", "air"),
    (137.0, 138.0, "Weather satellites", "fm", "space"), (144.0, 148.0, "2 m ham", "fm", "ham"),
    (150.8, 156.0, "VHF two-way", "fm", "public"), (156.0, 162.0, "Marine VHF", "fm", "public"),
    (162.4, 162.55, "NOAA weather", "fm", "broadcast"), (222.0, 225.0, "1.25 m ham", "fm", "ham"),
    (225.0, 400.0, "Military air", "am", "air"), (406.1, 420.0, "Federal", "fm", "public"),
    (420.0, 450.0, "70 cm ham", "fm", "ham"), (450.0, 462.5, "UHF two-way", "fm", "public"),
    (462.5, 467.8, "FRS / GMRS", "fm", "public"), (467.8, 470.0, "UHF two-way", "fm", "public"),
    (470.0, 608.0, "UHF TV", None, "broadcast"), (617.0, 652.0, "Cellular 600", None, "data"),
    (758.0, 775.0, "700 public safety", "fm", "public"), (851.0, 861.0, "800 two-way", "fm", "public"),
    (869.0, 894.0, "Cellular 850", None, "data"), (902.0, 928.0, "915 MHz ISM", "fm", "data"),
    (929.0, 932.0, "Paging", "fm", "data"), (1089.0, 1091.0, "ADS-B", None, "air"),
    (1240.0, 1300.0, "23 cm ham", "fm", "ham"), (1574.4, 1576.4, "GPS L1", None, "space"),
    (1616.0, 1626.5, "Iridium", None, "space"), (1675.0, 1710.0, "Weather satellites", None, "space"),
)

GROUP = "My frequencies"
STARTERS = (
    ("Air emergency", 121.5e6, "am", "Airband"), ("Weather 1", 162.55e6, "fm", "Weather"),
    ("Weather 2", 162.4e6, "fm", "Weather"), ("Weather 3", 162.475e6, "fm", "Weather"),
    ("Weather 4", 162.425e6, "fm", "Weather"), ("Weather 5", 162.45e6, "fm", "Weather"),
    ("Weather 6", 162.5e6, "fm", "Weather"), ("Weather 7", 162.525e6, "fm", "Weather"),
    ("Marine 16", 156.8e6, "fm", "Marine"), ("Marine 9", 156.45e6, "fm", "Marine"),
    ("Marine 22A", 157.1e6, "fm", "Marine"), ("Marine 13", 156.65e6, "fm", "Marine"),
    ("2 m calling", 146.52e6, "fm", "Ham"), ("70 cm calling", 446.0e6, "fm", "Ham"), ("APRS", 144.39e6, "fm", "Ham"),
) + tuple(("FRS %d" % (i + 1), hz, "fm", "FRS / GMRS") for i, hz in enumerate(
    [462.5625e6 + 25e3 * n for n in range(7)] + [467.5625e6 + 25e3 * n for n in range(7)] +
    [462.55e6 + 25e3 * n for n in range(8)]))

SDRPP_MODES = ("fm", "wbfm", "am", "dsb", "usb", "cw", "lsb", "raw")    # the numbers SDR++ writes


def band_at(hz):
    """The band a frequency is in, or None."""
    return next((b for b in BANDS if b[0] * 1e6 <= hz <= b[1] * 1e6), None)


def bands_between(low, high):
    return [b for b in BANDS if b[1] * 1e6 > low and b[0] * 1e6 < high]


def clean(entry):
    """A bookmark with every field right, or None."""
    try:
        hz = int(round(float(entry["hz"])))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    name = " ".join(str(entry.get("name") or "").split())[:40]
    mode = entry.get("mode") if entry.get("mode") in dsp.MODES else "fm"
    if not 0 < hz < 10**11 or not name:
        return None
    return {"name": name, "hz": hz, "mode": mode, "width": dsp.clean_width(mode, entry.get("width")),
            "group": " ".join(str(entry.get("group") or GROUP).split())[:30]}


def starters():
    return [clean({"name": name, "hz": hz, "mode": mode, "group": group}) for name, hz, mode, group in STARTERS]


class Bookmarks:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.items = starters()
        self.broken = False
        if self.path is not None and self.path.exists():
            try:
                rows = json.loads(self.path.read_text("utf-8"))["bookmarks"]
                self.items = [row for row in map(clean, rows) if row is not None]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.broken = True          # left as it is, until something is saved over it
        self._sort()

    def _sort(self):
        self.items.sort(key=lambda b: (b["hz"], b["name"]))

    def save(self):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.broken:
            self.path.replace(self.path.with_suffix(".broken.json"))
            self.broken = False
        fresh = self.path.with_suffix(".tmp")
        fresh.write_text(json.dumps({"bookmarks": self.items}, indent=1), "utf-8")
        fresh.replace(self.path)

    def groups(self):
        return sorted({b["group"] for b in self.items})

    def add(self, **entry):
        """Keep a frequency; the same frequency in the same group is replaced. Returns it, or None."""
        row = clean(entry)
        if row is not None:
            self.items = [b for b in self.items if (b["hz"], b["group"]) != (row["hz"], row["group"])] + [row]
            self._sort()
            self.save()
        return row

    def remove(self, row):
        self.items = [b for b in self.items if b is not row]
        self.save()

    def between(self, low, high):
        return [b for b in self.items if low <= b["hz"] <= high]

    def at(self, hz, reach):
        near = [b for b in self.items if abs(b["hz"] - hz) <= reach]
        return min(near, key=lambda b: abs(b["hz"] - hz)) if near else None

    # SDR++ files
    def take_sdrpp(self, path):
        """Add the bookmarks of an SDR++ frequency manager file, or of a list exported from it. How many."""
        try:
            data = json.loads(Path(path).read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("That file could not be read as a bookmark list") from exc
        lists = {}
        if isinstance(data, dict):
            if isinstance(data.get("lists"), dict):
                lists = {name: (row or {}).get("bookmarks") for name, row in data["lists"].items()
                         if isinstance(row, dict)}
            elif isinstance(data.get("bookmarks"), dict):
                lists = {Path(path).stem: data["bookmarks"]}
        found = []
        for group, marks in lists.items():
            for name, mark in (marks or {}).items() if isinstance(marks, dict) else ():
                if not isinstance(mark, dict):
                    continue
                number = mark.get("mode")
                mode = SDRPP_MODES[number] if type(number) is int and 0 <= number < len(SDRPP_MODES) else "fm"
                row = clean({"name": name, "hz": mark.get("frequency"), "mode": mode, "width": mark.get("bandwidth"),
                             "group": group})
                if row is not None:
                    found.append(row)
        if not found:
            raise ValueError("No SDR++ bookmarks in that file")
        fresh = {(b["hz"], b["group"]) for b in found}
        self.items = [b for b in self.items if (b["hz"], b["group"]) not in fresh] + found
        self._sort()
        self.save()
        return len(found)

    def write_sdrpp(self, path):
        """The whole list, as SDR++ imports it."""
        marks = {}
        for b in self.items:
            name, n = b["name"], 2
            while name in marks:
                name, n = "%s (%d)" % (b["name"], n), n + 1
            marks[name] = {"bandwidth": float(b["width"]), "frequency": float(b["hz"]),
                           "mode": SDRPP_MODES.index(b["mode"])}
        Path(path).write_text(json.dumps({"bookmarks": marks}, indent=4), "utf-8")
        return len(marks)


def channels(low, high, step, mode, width):
    """Every channel from low to high Hz, for the scanner. ValueError says what is wrong."""
    if not all(math.isfinite(v) for v in (low, high, step)) or high <= low:
        raise ValueError("A scan goes from a lower frequency to a higher one")
    if step < 1000:
        raise ValueError("The step is in kHz, such as 25 or 12.5")
    count = int((high - low) / step + 1.000001)
    if count > 20_000:
        raise ValueError("Too many channels: use a bigger step or a shorter range")
    return [(int(round(low + i * step)), mode, width, "") for i in range(count)]
