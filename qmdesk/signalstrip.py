"""Pick a signal in the Wardrive list, and this line says whether it was heard before, and keeps it as a bookmark."""

import time

from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from . import oui, signalmarks, theme, units
from .historyindex import Lane
from .widgets import ElideLabel, button

KINDS = {"WIFI": "Wi-Fi", "BLE": "Bluetooth LE", "BT": "Bluetooth classic"}
SWAPS = ("This address looks like a private one, which its device swaps for another every so often. The same device "
         "can come back under an address that no log and no bookmark knows.")


def swaps(kind, mac):
    """True when the device probably changes this address. Never said without a list of makers to check it with."""
    if kind != "WIFI" and not oui.VENDORS.available:
        return False
    return signalmarks.rotating(kind, mac, oui.VENDORS.name(mac) not in (oui.UNKNOWN, oui.RANDOM))


def day_time(value, now=None):
    """'today 18:02', 'yesterday 18:02' or 'Sat 12 Dec 2026, 18:02'."""
    if value is None:
        return "at an unknown time"
    try:
        then, today = time.localtime(value), time.localtime(time.time() if now is None else now)
    except (ValueError, OverflowError, OSError):
        return "at an unknown time"
    clock = time.strftime("%H:%M", then)
    if then[:3] == today[:3]:
        return "today " + clock
    noon = time.mktime((*today[:3], 12, 0, 0, 0, 0, -1))
    if then[:3] == time.localtime(noon - 86400)[:3]:
        return "yesterday " + clock
    return time.strftime("%a %d %b %Y, ", then) + clock


def times(count):
    return {1: "once", 2: "twice"}.get(count, "%s times" % format(count, ","))


def earlier_words(found, error="", current=True, here=None, miles=False):
    """What the history index says about a signal from before this drive, in one line."""
    if error:
        return "Its history could not be read: " + error
    if found is None:
        return "Looking through your earlier logs…"
    if found["last_sync"] is None:
        return "Your earlier logs are not indexed yet. History does that."
    if found["visits"]:
        words = "Heard %s before, last %s" % (times(found["visits"]), day_time(found["last"]))
    elif found["records"]:
        words = "In %s earlier record%s, last %s" % (format(found["records"], ","), "" if found["records"] == 1 else "s",
                                                    day_time(found["last"]))
    else:
        words = "Not heard before"
    if here and found["lat"] is not None:
        from .core import distance_m
        words += ", %s from here" % units.distance(distance_m(here, (found["lat"], found["lon"])), miles)
    if not current:
        words += " (logs up to %s)" % day_time(found["last_sync"])
    return words


class SignalStrip(QFrame):
    """The signal picked in the live list: what it is, when it was heard before, Bookmark and History."""

    mark = Signal(dict)
    history = Signal(dict)
    closed = Signal()

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl, self.row, self.found, self.error = ctl, None, None, ""
        self.index = None
        self._asked = None
        self.setObjectName("card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 6, 5)
        lay.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.name = ElideLabel()
        self.name.setFont(theme.ui_font(10, QFont.Weight.Bold))
        self.words = ElideLabel()
        self.words.setObjectName("muted")
        self.words.setFont(theme.ui_font(9))
        words.addWidget(self.name)
        words.addWidget(self.words)
        lay.addLayout(words, 1)
        self.b_mark = button("☆ Bookmark", None, lambda: self.row and self.mark.emit(self.row))
        self.b_history = button("History", None, lambda: self.row and self.history.emit(self.row))
        self.b_history.setToolTip("Every time this signal was heard before: the days, the times and the places")
        self.b_close = button("✕", "filter", self.clear)
        self.b_close.setToolTip("Close")
        self.b_close.setAccessibleName("Close the picked signal")
        for b in (self.b_mark, self.b_history, self.b_close):
            lay.addWidget(b)
        self.lane = Lane(self)
        self.lane.ready.connect(self._ready)
        self.hide()

    @property
    def key(self):
        return (self.row["kind"], self.row["mac"].upper()) if self.row else None

    def set_narrow(self, narrow):
        self._narrow = narrow
        self.show_mark()

    def pick(self, row, index):
        """Show a row of the live list. `index` is the window's HistoryIndex."""
        again = self.key == (row["kind"], row["mac"].upper())
        self.row, self.index = dict(row), index
        if not again:
            self.found, self.error = None, ""
        self.show()
        self.ask()

    def ask(self):
        """Read its history. Only what is from before this drive counts: the rest is on screen."""
        if self.row is None or self.index is None:
            return
        self._asked = self.ctl.drive_began if self.ctl.wardriving else None
        self.lane.ask(self.index.store.before, *self.key, when=self._asked)
        self.show_mark()

    def clear(self):
        self.lane.drop()
        self.row = self.found = None
        self.hide()
        self.closed.emit()

    def _ready(self, found, error):
        self.found, self.error = found, error
        self.show_mark()

    def show_mark(self):
        if self.row is None:
            return
        kind, mac = self.key
        kept = self.ctl.marks.get(kind, mac)
        name = (signalmarks.title(kept) if kept else self.row.get("name")) or mac
        self.name.setText(("★ " if kept else "") + name)
        self.name.setToolTip("%s  ·  %s  ·  %s" % (name, KINDS.get(kind, kind), mac))
        fix = self.ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        words = earlier_words(self.found, self.error, self.index is None or self.index.current, here,
                              units.imperial(self.ctl.cfg, self.ctl.prefs))
        self.words.setText("%s  ·  %s" % (words, mac) if name != mac else words)
        self.words.setToolTip(words + ("\n" + SWAPS if swaps(kind, mac) else ""))
        star = "★" if kept else "☆"
        self.b_mark.setText(star if getattr(self, "_narrow", False) else star + (" Bookmarked" if kept else " Bookmark"))
        self.b_mark.setAccessibleName("Remove the bookmark" if kept else "Bookmark this signal")
        self.b_mark.setToolTip("Remove it from Bookmarks" if kept else
                               "Keep this signal in Bookmarks, to see later when and where it was heard")
