"""Bookmarked signals: Wi-Fi and Bluetooth identifiers kept to look up again, with what was noted about them.

A bookmark is one recorded address in one protocol, exactly as Device History matches it. A name is only a note: two
signals that share a name stay two bookmarks. Where and when a signal was heard is never copied here; that is read
from the local history index (devicehistory.py). One JSON file, no Qt."""

import json
import os
import time
from pathlib import Path

from .devicehistory import KINDS, _number, _position, address, protocol

LIMIT = 2000                # bookmarks in one list
LABEL, NOTE = 80, 1000      # characters kept


def key_of(kind, mac):
    """(protocol, address) as the history index stores them, or None."""
    kind, mac = protocol(kind), address(mac)
    return (kind, mac) if kind in KINDS and mac else None


def rotating(kind, mac, public=False):
    """True when an address looks like one its device swaps for another every so often. `public` says that the
    address has a registered maker, which such addresses do not.

    A Bluetooth LE private address starts 00 or 01 in its two highest bits and stands for no maker, so an address
    like that is a hint and no proof. Wi-Fi marks its made-up addresses with a bit of their own."""
    try:
        first = int(str(mac)[:2], 16)
    except ValueError:
        return False
    if kind == "WIFI":
        return bool(first & 2)
    return kind == "BLE" and first < 0x80 and not public


def _words(value, limit):
    return " ".join(str(value or "").replace("\x00", "").split())[:limit]


def clean(entry):
    """A bookmark with every field right, or None."""
    if not isinstance(entry, dict):
        return None
    key = key_of(entry.get("kind"), entry.get("address"))
    if key is None:
        return None
    lat, lon = _position(entry.get("lat"), entry.get("lon"))
    return {"kind": key[0], "address": key[1], "name": _words(entry.get("name"), LABEL),
            "label": _words(entry.get("label"), LABEL),
            "note": str(entry.get("note") or "").replace("\x00", "").strip()[:NOTE],
            "tell": entry.get("tell") is not False, "at": _number(entry.get("at")),
            "lat": lat, "lon": lon, "rssi": _number(entry.get("rssi"))}


def title(mark):
    """What a bookmark is called on screen: the user's own name for it, else the recorded one, else its address."""
    return mark["label"] or mark["name"] or mark["address"]


class SignalMarks:
    """Used from the window's thread only. `revision` goes up with every change."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.items = {}
        self.revision = 0
        self.error = ""
        self._unread = False        # there is a file, and it could not be understood
        if self.path is not None and self.path.exists():
            try:
                rows = json.loads(self.path.read_text("utf-8"))["bookmarks"]
                if not isinstance(rows, list):
                    raise ValueError("not a list of bookmarks")
                for row in map(clean, rows[:LIMIT]):
                    if row is not None:
                        self.items[row["kind"], row["address"]] = row
            except (OSError, ValueError, KeyError, TypeError):
                self._unread = True
                self.error = "The saved bookmarks could not be read. That file is kept beside the new one."

    def __len__(self):
        return len(self.items)

    def __contains__(self, key):
        return key in self.items

    def get(self, kind, mac):
        return self.items.get(key_of(kind, mac))

    def all(self):
        return list(self.items.values())

    def _save(self, items):
        """Written whole and swapped in, before the list on screen changes: what is shown is what is saved."""
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._unread:
                os.replace(self.path, self.path.with_name("%s.unreadable-%d" % (self.path.name, time.time())))
                self._unread = False
            fresh = self.path.with_name(self.path.name + ".tmp")
            with fresh.open("w", encoding="utf-8") as stream:
                json.dump({"version": 1, "bookmarks": list(items.values())}, stream, indent=1, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(fresh, self.path)
        self.items = items
        self.error = ""
        self.revision += 1

    def add(self, kind, mac, name="", **more):
        """Keep a signal. One already kept is left as it is. Returns the bookmark; ValueError or OSError says why not."""
        row = clean(dict(more, kind=kind, address=mac, name=name, at=more.get("at") or time.time()))
        if row is None:
            raise ValueError("Enter a full Wi-Fi or Bluetooth address, such as AA:BB:CC:DD:EE:FF")
        key = row["kind"], row["address"]
        if key in self.items:
            return self.items[key]
        if len(self.items) >= LIMIT:
            raise ValueError("The bookmark list is full (%s). Remove some first" % format(LIMIT, ","))
        self._save(self.items | {key: row})
        return row

    def change(self, kind, mac, **fields):
        """Set the label, the note or whether to tell of it. Returns the bookmark, or None when there is none."""
        key = key_of(kind, mac)
        if key not in self.items:
            return None
        row = clean(dict(self.items[key], **{k: v for k, v in fields.items() if k in ("label", "note", "tell")}))
        if row != self.items[key]:
            self._save(self.items | {key: row})
        return row

    def remove(self, kind, mac):
        key = key_of(kind, mac)
        if key in self.items:
            self._save({k: v for k, v in self.items.items() if k != key})
            return True
        return False


class Watch:
    """Bookmarked signals heard on this drive, each told of once."""

    def __init__(self):
        self._source = None
        self._told = set()

    def fresh(self, source, marks, heard):
        """The bookmarks to tell of now. `heard` is {key: {"first", ...}} of the running drive or Recon session."""
        if source != self._source:
            self._source, self._told = source, set()
        out = []
        for key, seen in heard.items():
            mark = marks.items.get(key)
            if mark is None or key in self._told:
                continue
            self._told.add(key)
            # Bookmarked while it was being heard: that is no news.
            if mark["tell"] and not (mark["at"] is not None and seen["first"] <= mark["at"]):
                out.append((mark, seen))
        return out
