"""Import: wardrive logs from other devices and other wardrivers, into this computer's own log library.

Every log is turned into a WigleWifi-1.6 CSV (gzipped) in <data root>/logs/imported/, so the Logs page, Analyze,
Sightings and every report read it like one of the app's own drives. What each file came from is kept in
imported/index.json, so the same file (or the same Biscuit drive) is never imported twice.

Read here, plain or inside .zip, .gz, .bz2, .xz and .tar archives (nested too):
  - WiGLE CSV, any version (WiGLE WiFi Wardriving, the CardputerZero, ESP32 wardrivers, Kismet's wiglecsv ...)
  - Kismet: .kismet (its SQLite log), .netxml with its .gpsxml, .nettxt, and the old semicolon .csv
  - NetStumbler: .ns1 (binary) and the wi-scan text export
  - GPX and KML waypoints with a MAC address (inSSIDer, WiFiFoFum, G-Mon and their kin)
  - Apple consolidated.db (WifiLocation)
  - Biscuit Manager backups (.biscuitbackup, a SQLite library of every drive): each drive becomes one log.
    The backup's saved passwords and keys are never read.
  - Any other CSV, TSV or JSON log with a MAC and a position in it, matched by its column names.

No Qt in here, so an import runs in a worker thread and is tested on its own.
"""

import bz2
import calendar
import csv
import functools
import gzip
import hashlib
import io
import json
import lzma
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import tarfile
import tempfile
import threading
import time
from urllib.parse import quote
import xml.etree.ElementTree as ET
import zipfile

FOLDER = "imported"
INDEX = "index.json"
COLUMNS = ("MAC", "SSID", "AuthMode", "FirstSeen", "Channel", "Frequency", "RSSI", "CurrentLatitude",
           "CurrentLongitude", "AltitudeMeters", "AccuracyMeters", "RCOIs", "MfgrId", "Type")
SUFFIX = ".wigle.csv.gz"
MIN_EPOCH = 946684800            # 2000-01-01: a clock before this was never set
ROW_SECONDS = 5.0                # Kismet logs every packet: keep one row a device this often ...
ROW_METRES = 15.0                # ... or when it has moved this far
MAX_DEPTH = 4                    # archives inside archives
MAX_MEMBERS = 20000
MIN_UNPACK_FREE = 256 * 1024 * 1024
UNPACK_SPACE_INTERVAL = 16 * 1024 * 1024
IDENTITY_CACHE = 32768           # larger individual drives count unique identities on disk
MAX_JSON_LINE = 1024 * 1024       # JSONL streams one bounded record at a time
MAX_JSON_DOCUMENT = 64 * 1024 * 1024  # nested JSON documents require a complete parse
CELL_TYPES = ("GSM", "LTE", "WCDMA", "NR", "CDMA", "UMTS")

# What each format is called on screen.
WIGLE, KISMET_DB, NETXML, GPSXML, NETTXT, KISMET_CSV = ("WiGLE CSV", "Kismet", "Kismet netxml", "Kismet gpsxml",
                                                         "Kismet nettxt", "Kismet CSV")
NS1, WISCAN, GPX, KML, APPLE, BISCUIT, CSV_LOG, JSON_LOG = ("NetStumbler", "NetStumbler wi-scan", "GPX", "KML",
                                                            "Apple consolidated.db", "Biscuit backup", "CSV log",
                                                            "JSON log")
ARCHIVE = "archive"

# The Open dialog's filter: every file this can read.
PATTERNS = ("*.csv", "*.gz", "*.zip", "*.tar", "*.tgz", "*.bz2", "*.xz", "*.txt", "*.tsv", "*.json", "*.jsonl",
            "*.kismet", "*.netxml", "*.gpsxml", "*.nettxt", "*.ns1", "*.wiscan", "*.gpx", "*.kml", "*.db",
            "*.sqlite", "*.biscuitbackup", "*.log")
FILE_FILTER = ("Wardrive logs (%s);;All files (*)" % " ".join(PATTERNS))


class Cancelled(Exception):
    pass


class NotALog(ValueError):
    pass


# Where imported logs live
def folder(root):
    return Path(root) / "logs" / FOLDER


def log_paths(root):
    """Every imported log, newest name first."""
    d = folder(root)
    try:
        return sorted(list(d.glob("*" + SUFFIX)) + list(d.glob("*.wigle.csv")), reverse=True)
    except OSError:
        return []


_index_lock = threading.Lock()


def load_index(root):
    try:
        data = json.loads((folder(root) / INDEX).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("files", {})
            data.setdefault("sources", {})
            data.setdefault("biscuit", {})
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "files": {}, "sources": {}, "biscuit": {}}


def save_index(root, index):
    d = folder(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (INDEX + ".part")
    tmp.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, d / INDEX)


def about(root, name=None):
    """What the index knows of the imported log called name (or of every one, by name)."""
    files = load_index(root)["files"]
    return files.get(name, {}) if name is not None else files


def forget(root, names):
    """Deleted imported logs leave the index, so their source can be imported again."""
    names = set(names)
    with _index_lock:
        index = load_index(root)
        if not any(n in index["files"] for n in names):
            return
        for n in names:
            index["files"].pop(n, None)
        for key in list(index["sources"]):
            left = [f for f in index["sources"][key].get("files", []) if f not in names]
            if left:
                index["sources"][key]["files"] = left
            else:
                del index["sources"][key]
        for sid in [s for s, f in index["biscuit"].items() if f in names]:
            del index["biscuit"][sid]
        save_index(root, index)


# Values
_MAC = re.compile(r"(?<![0-9A-Fa-f:])([0-9A-Fa-f]{1,2}(?:[:\-][0-9A-Fa-f]{1,2}){5})(?![0-9A-Fa-f])")
_MAC_BARE = re.compile(r"^[0-9A-Fa-f]{12}$")
_MAC17 = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}")


def mac_of(value):
    """aa:bb:cc:dd:ee:ff from 'AA-BB-CC-DD-EE-FF', '0:1a:2b:3c:4d:5e', 'aabbccddeeff', or None."""
    if value is None:
        return None
    text = str(value).strip()
    if len(text) == 17 and _MAC17.fullmatch(text):
        return text.lower()
    if _MAC_BARE.match(text):
        return ":".join(text[i:i + 2] for i in range(0, 12, 2)).lower()
    m = _MAC.search(text)
    if not m:
        return None
    parts = re.split(r"[:\-]", m.group(1))
    return ":".join(p.zfill(2) for p in parts).lower()


def num(value, cast=float):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return None
        return cast(value)
    text = str(value).strip()
    if text.count(",") == 1 and "." not in text:
        text = text.replace(",", ".")       # 38,8826 in a European log
    try:
        return cast(text)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", text)
        if not m:
            return None
        try:
            return cast(float(m.group(0)))
        except ValueError:
            return None


def coord(value, kind):
    """A latitude or longitude from 51.5, '51.5', 'N 51.5', '51.5 N' or '-0.12 W'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().upper()
    sign = 1.0
    for letter in ("S", "W"):
        if text.startswith(letter) or text.endswith(letter):
            sign = -1.0
    text = text.strip("NSEW ").strip()
    v = num(text)
    if v is None:
        return None
    return sign * v


def good_place(lat, lon):
    return (lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 and
            not (abs(lat) < 1e-6 and abs(lon) < 1e-6))


_TIME_FORMATS = (("%Y-%m-%d %H:%M:%S", True), ("%Y-%m-%dT%H:%M:%S", True), ("%Y/%m/%d %H:%M:%S", True),
                 ("%m/%d/%Y %H:%M:%S", True), ("%d/%m/%Y %H:%M:%S", True), ("%a %b %d %H:%M:%S %Y", False),
                 ("%m/%d/%Y %I:%M:%S %p", True), ("%Y-%m-%d %H:%M", True), ("%Y%m%d-%H%M%S", True))


def epoch_of(value, utc=True):
    """Seconds since 1970 from epoch seconds or milliseconds, ISO 8601, WiGLE's FirstSeen or Kismet's ctime.
    Text without a zone is UTC unless utc is False (Kismet writes its own local time)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        v = float(value)
    else:
        text = str(value).strip()
        try:
            v = float(text)
        except ValueError:
            v = None
        if v is None:
            iso = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$", text)
            if iso:
                base = calendar.timegm(time.strptime(iso.group(1) + " " + iso.group(2), "%Y-%m-%d %H:%M:%S"))
                zone = iso.group(4)
                if zone and zone != "Z":
                    sign = -1 if zone[0] == "+" else 1
                    hh, mm = int(zone[1:3]), int(zone[-2:])
                    base += sign * (hh * 3600 + mm * 60)
                elif not zone and not utc:
                    base = time.mktime(time.strptime(iso.group(1) + " " + iso.group(2), "%Y-%m-%d %H:%M:%S"))
                return float(base) + (float(iso.group(3)) if iso.group(3) else 0.0)
            short = re.sub(r"\s+", " ", text)
            for fmt, as_utc in _TIME_FORMATS:
                try:
                    parsed = time.strptime(short[:40], fmt)
                except ValueError:
                    continue
                return float(calendar.timegm(parsed) if (as_utc and utc) else time.mktime(parsed))
            return None
    if v > 1e17:        # nanoseconds
        v /= 1e9
    elif v > 1e14:      # microseconds
        v /= 1e6
    elif v > 1e11:      # milliseconds
        v /= 1000.0
    return v if v >= MIN_EPOCH else None


def channel_freq(channel):
    """The centre frequency (MHz) of a 2.4 or 5 GHz channel; 6 GHz numbers overlap, so they get none."""
    ch = num(channel, int)
    if not ch:
        return None
    if 1 <= ch <= 13:
        return 2407 + 5 * ch
    if ch == 14:
        return 2484
    if 32 <= ch <= 177:
        return 5000 + 5 * ch
    return None


def freq_mhz(value):
    f = num(value)
    if not f:
        return None
    if f > 1e8:          # Hz
        f /= 1e6
    elif f > 1e5:        # kHz (Kismet)
        f /= 1000.0
    elif f < 10:         # GHz
        f *= 1000.0
    return int(round(f))


def freq_channel(f):
    if not f:
        return None
    if f == 2484:
        return 14
    if 2412 <= f <= 2472:
        return (f - 2407) // 5
    if 5150 <= f <= 5895:
        return (f - 5000) // 5
    if 5955 <= f <= 7115:
        return (f - 5950) // 5
    return None


@functools.lru_cache(maxsize=4096)
def auth_of(text, privacy=False):
    """A WiGLE-style AuthMode ([WPA2-PSK-CCMP][ESS]) from any tool's words for a network's security."""
    raw = str(text or "").strip()
    t = raw.upper().replace("_", "-")
    if "[" in raw and "_" not in raw and re.search(r"\[(WPA|WEP|RSN|OWE|SAE|ESS|IBSS|WPS|EAP)", t) and \
            "OPEN" not in t:
        return raw if ("[ESS]" in t or "[IBSS]" in t) else raw + "[ESS]"
    words = set(re.findall(r"[A-Z0-9.]+", t))
    has = lambda *ws: any(w in t for w in ws)
    out = []
    if has("WEP"):
        out.append("[WEP]")
    elif has("OWE"):
        out.append("[OWE]")
    else:
        eap = has("EAP", "802.1X", "ENTERPRISE", "MGT", "LEAP", "PEAP", "TTLS")
        sae = has("SAE", "WPA3")
        wpa2 = has("WPA2") or bool(re.search(r"RSN-[^\]]*PSK", t)) or (has("RSN", "AES-CCM", "CCMP") and not sae)
        wpa1 = bool(re.search(r"WPA(?![23])", t)) and not wpa2 and not sae
        if "WPA" in words and "AES-CCM" in t:      # Kismet netxml writes WPA2 as WPA+AES-CCM
            wpa1, wpa2 = False, True
        if re.search(r"WPA(?![23])", t) and has("WPA2") and not sae:
            wpa1 = True                            # WPA/WPA2 mixed
        mode = "EAP" if eap else "PSK"
        if wpa1:
            out.append("[WPA-%s-TKIP]" % mode)
        if wpa2 or (sae and has("TRANSITION")):
            out.append("[WPA2-%s-CCMP]" % mode)
        if sae:
            # WPA3-Personal is SAE; WPA3-Enterprise keeps EAP (192-bit suite or not).
            out.append("[WPA3-EAP-CCMP]" if eap else "[RSN-SAE-CCMP]")
        if not out and privacy:
            out.append("[WEP]")
    if "[IBSS]" in t or "AD-HOC" in t or "ADHOC" in t:
        out.append("[IBSS]")
    else:
        out.append("[ESS]")
    if "WPS" in t:
        out.insert(len(out) - 1, "[WPS]")
    return "".join(out)


def one_line(text):
    return re.sub(r"[\r\n\t\x00]+", " ", str(text or "")).strip()


# Rows
def wifi_row(mac, ssid, auth, t, rssi, lat, lon, channel=None, freq=None, alt=None, acc=None):
    f = freq_mhz(freq) if freq else None
    ch = num(channel, int) or freq_channel(f)
    f = f or channel_freq(ch)
    return {"mac": mac, "ssid": ssid, "auth": auth, "t": t, "channel": ch or 0, "freq": f or "", "rssi": rssi,
            "lat": lat, "lon": lon, "alt": alt, "acc": acc, "mfgr": "", "type": "WIFI"}


def bt_row(mac, name, t, rssi, lat, lon, kind="BLE", mfgr=None, alt=None, acc=None):
    return {"mac": mac, "ssid": name, "auth": "Misc [LE]" if kind == "BLE" else "Misc [BT]", "t": t, "channel": 0,
            "freq": "", "rssi": rssi, "lat": lat, "lon": lon, "alt": alt, "acc": acc,
            "mfgr": "" if mfgr is None else mfgr, "type": kind}


def cell_row(key, operator, tech, t, rssi, lat, lon, channel=None, alt=None, acc=None):
    tech = (tech or "LTE").upper()
    tech = tech if tech in CELL_TYPES else "LTE"
    return {"mac": key, "ssid": operator, "auth": tech, "t": t, "channel": channel or 0, "freq": "",
            "rssi": rssi, "lat": lat, "lon": lon, "alt": alt, "acc": acc, "mfgr": "", "type": tech}


def _fmt(v, digits=None):
    if v is None or v == "":
        return ""
    if digits is not None and isinstance(v, float):
        return ("%%.%df" % digits) % v
    return v


class Writer:
    """One local imported log. Wi-Fi/Bluetooth rows retain unknown time/position.

    Imported logs are not submitted to online platforms. Keeping missing fields
    blank lets Device History reference observations without inventing evidence.
    """

    def __init__(self, directory, source, meta):
        self.directory = Path(directory)
        self.source = source            # short word for the file name: biscuit, kismet, netstumbler ...
        self.meta = dict(meta)
        self.part = self.directory / (".%s-%d-%d.part" % (source, os.getpid(), id(self)))
        self.raw = None
        self.gz = None
        self.text = None
        self.out = None
        self.rows = self.wifi = self.bluetooth = self.cells = 0
        self.first = self.last = None
        self.lat = [90.0, -90.0]
        self.lon = [180.0, -180.0]
        self.macs = set()
        self._identities = None
        self._counts = None
        self._identity_path = self.part.with_suffix(".ids")
        self.unlocated = self.untimed = 0
        self.last_row = None

    def _open(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.raw = open(self.part, "wb")
        self.gz = gzip.GzipFile(fileobj=self.raw, mode="wb", compresslevel=6, mtime=0)
        self.text = io.TextIOWrapper(self.gz, encoding="utf-8", newline="")
        self.out = csv.writer(self.text, lineterminator="\n")
        m = self.meta
        self.out.writerow(["WigleWifi-1.6", "appRelease=%s" % one_line(m.get("app") or m.get("format") or ""),
                           "model=%s" % one_line(m.get("model") or ""), "release=",
                           "device=%s" % one_line(m.get("device") or ""), "display=", "board=",
                           "brand=%s" % one_line(m.get("brand") or "Imported")])
        self.out.writerow(COLUMNS)

    def add(self, r):
        lat, lon, t = r.get("lat"), r.get("lon"), num(r.get("t"))
        kind = r.get("type") or "WIFI"
        located = good_place(lat, lon)
        timed = t is not None and MIN_EPOCH <= t <= 253402300799
        if not r.get("mac") or kind not in ("WIFI", "BLE", "BT") and (not located or not timed):
            return False
        rssi = r.get("rssi")
        rssi = int(round(max(-127.0, min(0.0, float(rssi))))) if isinstance(rssi, (int, float)) else ""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) if timed else ""
        row = [r["mac"], one_line(r.get("ssid")), r.get("auth") or "", stamp, r.get("channel") or 0,
               r.get("freq") or "", rssi, "%.7f" % lat if located else "", "%.7f" % lon if located else "",
               _fmt(r.get("alt"), 1), _fmt(r.get("acc"), 1), "", r.get("mfgr", ""), kind]
        if row == self.last_row:
            return False
        self.last_row = row
        if self.out is None:
            self._open()
        self.out.writerow(row)
        self.rows += 1
        kind = row[13]
        if kind == "WIFI":
            self.wifi += 1
        elif kind in ("BLE", "BT"):
            self.bluetooth += 1
        else:
            self.cells += 1
        self._remember(kind, row[0])
        self.unlocated += not located
        self.untimed += not timed
        if timed:
            self.first = t if self.first is None else min(self.first, t)
            self.last = t if self.last is None else max(self.last, t)
        if located:
            self.lat = [min(self.lat[0], lat), max(self.lat[1], lat)]
            self.lon = [min(self.lon[0], lon), max(self.lon[1], lon)]
        return True

    def _remember(self, kind, mac):
        if self._identities is None:
            self.macs.add((kind, mac))
            if len(self.macs) <= IDENTITY_CACHE:
                return
            self._identities = sqlite3.connect(self._identity_path)
            self._identities.execute("PRAGMA journal_mode=OFF")
            self._identities.execute("PRAGMA synchronous=OFF")
            self._identities.execute("PRAGMA cache_size=-1024")
            self._identities.execute("PRAGMA temp_store=FILE")
            self._identities.execute("CREATE TABLE ids(kind TEXT,mac TEXT,PRIMARY KEY(kind,mac)) WITHOUT ROWID")
            self._identities.executemany("INSERT INTO ids VALUES(?,?)", self.macs)
            self.macs.clear()
        else:
            self._identities.execute("INSERT OR IGNORE INTO ids VALUES(?,?)", (kind, mac))

    def _identity_counts(self):
        if self._counts is not None:
            return self._counts
        groups = {"wifi": ("WIFI",), "bluetooth": ("BLE", "BT")}
        if self._identities is None:
            return {"wifi": len({m for k, m in self.macs if k == "WIFI"}),
                    "bluetooth": len({m for k, m in self.macs if k in ("BLE", "BT")}),
                    "cells": len({m for k, m in self.macs if k not in ("WIFI", "BLE", "BT")})}
        counts = {name: self._identities.execute("SELECT COUNT(DISTINCT mac) FROM ids WHERE kind IN (%s)" %
                      ",".join("?" for _ in kinds), kinds).fetchone()[0] for name, kinds in groups.items()}
        counts["cells"] = self._identities.execute(
            "SELECT COUNT(DISTINCT mac) FROM ids WHERE kind NOT IN ('WIFI','BLE','BT')").fetchone()[0]
        return counts

    def _close_identities(self):
        if self._identities is not None:
            self._identities.close()
            self._identities = None
        self.macs.clear()
        self._identity_path.unlink(missing_ok=True)

    def discard(self):
        for f in (self.text, self.raw):
            try:
                if f is not None:
                    f.close()
            except (OSError, ValueError):
                pass
        self.text = self.raw = self.out = None
        self._close_identities()
        try:
            self.part.unlink()
        except OSError:
            pass

    def finish(self, taken=()):
        """Close and name the file after when it starts. Returns its Path, or None when it held nothing."""
        if self.out is None or not self.rows:
            self.discard()
            return None
        self.text.close()
        self.raw.close()
        self.text = self.raw = self.out = None
        self._counts = self._identity_counts()
        self._close_identities()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.first)) if self.first is not None else "undated"
        n = 0
        while True:
            name = "%s_%s%s%s" % (self.source, stamp, "" if not n else "-%d" % n, SUFFIX)
            target = self.directory / name
            if not target.exists() and name not in taken:
                break
            n += 1
        os.replace(self.part, target)
        return target

    def facts(self):
        return {"rows": self.rows, **self._identity_counts(), "unlocated": self.unlocated, "untimed": self.untimed,
                "start": self.first, "end": self.last,
                "bounds": [self.lat[0], self.lon[0], self.lat[1], self.lon[1]] if self.rows > self.unlocated else None}


class Thinner:
    """Kismet and friends log every packet. Keep a device's row when time or place has moved on enough."""

    def __init__(self, seconds=ROW_SECONDS, metres=ROW_METRES):
        self.seconds, self.metres = seconds, metres
        self.last = {}

    def keep(self, key, t, lat, lon, rssi=None):
        was = self.last.get(key)
        if was is not None:
            t0, lat0, lon0, best = was
            near = abs(lat - lat0) * 111000 < self.metres and abs(lon - lon0) * 111000 * \
                max(0.1, math.cos(math.radians(lat))) < self.metres
            if abs(t - t0) < self.seconds and near and (rssi is None or best is None or rssi <= best):
                return False
        self.last[key] = (t, lat, lon, rssi)
        return True


# Generic tables (CSV, TSV, JSON): matched by column names
ALIASES = {
    "mac": ("mac", "bssid", "macaddress", "macaddr", "address", "devmac", "identifier", "bdaddr", "sourcemac",
            "netid", "originalidentifier", "identitykey"),
    "ssid": ("ssid", "essid", "networkname", "name", "devicename", "network", "localname", "btname"),
    "lat": ("currentlatitude", "latitude", "lat", "gpsbestlat", "bestlat", "gpslat", "gpslatitude", "trilat",
            "peaklat", "avglat", "gpsminlat"),
    "lon": ("currentlongitude", "longitude", "lon", "lng", "long", "gpsbestlon", "bestlon", "gpslon", "gpslng",
            "gpslongitude", "trilong", "peaklon", "avglon", "gpsminlon"),
    "rssi": ("rssi", "signal", "signaldbm", "level", "bestsignal", "dbm", "maxsignal", "maxsignaldbm", "strength",
             "signalstrength", "bestlevel", "power"),
    "channel": ("channel", "chan", "ch", "primarychannel", "channelid"),
    "freq": ("frequency", "freq", "freqmhz", "frequencymhz", "capturedfrequencymhz"),
    "auth": ("authmode", "auth", "encryption", "security", "capabilities", "crypt", "privacy", "authtype",
             "authentication", "cipher", "enc"),
    "time": ("firstseen", "firsttime", "timestamp", "time", "datetime", "date", "seen", "utc", "lastseen",
             "lasttime", "lastupdt", "when", "ts", "tssec"),
    "alt": ("altitudemeters", "altitude", "alt", "elevation", "gpsbestalt"),
    "acc": ("accuracymeters", "accuracy", "hacc", "horizontalaccuracy", "hdop"),
    "type": ("type", "kind", "devicetype", "phy", "phyname", "nettype", "radio", "namespace", "technology"),
    "mfgr": ("mfgrid", "manufacturerid", "manufacturer", "companyid", "mfg"),
}
_KEY = re.compile(r"[^a-z0-9]")


def _norm(key):
    return _KEY.sub("", str(key).lower())


def column_map(keys):
    """{field: original key} for whichever of a table's column names mean something here."""
    by_norm = {}
    for k in keys:
        by_norm.setdefault(_norm(k), k)
    out = {}
    for field, names in ALIASES.items():
        for n in names:
            if n in by_norm:
                out[field] = by_norm[n]
                break
    return out


def _kind_of(value, auth=""):
    v = str(value or "").upper()
    if not v:
        return "BLE" if "[LE]" in str(auth).upper() else "WIFI"
    if "LE" in v.split() or "BLE" in v or "BTLE" in v or "LOW ENERGY" in v:
        return "BLE"
    if "BLUETOOTH" in v or v in ("BT", "BR/EDR", "CLASSIC"):
        return "BT" if "BLE" not in v else "BLE"
    for c in CELL_TYPES:
        if c in v:
            return c
    return "WIFI"


def row_from_record(rec, cols):
    """One row from a CSV/JSON record, given column_map(); None when it has no device or no place."""
    get = lambda f: rec.get(cols[f]) if f in cols else None
    kind = _kind_of(get("type"), get("auth"))
    lat, lon = coord(get("lat"), "lat"), coord(get("lon"), "lon")
    t = epoch_of(get("time"))
    rssi = num(get("rssi"))
    alt, acc = num(get("alt")), num(get("acc"))
    if kind in CELL_TYPES:
        key = str(get("mac") or "").strip()
        return cell_row(key, get("ssid"), kind, t, rssi, lat, lon, num(get("channel"), int), alt, acc) if key \
            else None
    mac = mac_of(get("mac"))
    if mac is None:
        return None
    if kind in ("BLE", "BT"):
        m = get("mfgr")
        mf = None
        if m not in (None, ""):
            ms = str(m).strip()
            mf = int(ms, 16) if re.fullmatch(r"(0x)?[0-9A-Fa-f]{4}", ms) and not ms.isdigit() else num(ms, int)
        return bt_row(mac, get("ssid"), t, rssi, lat, lon, kind, mf, alt, acc)
    auth = get("auth")
    auth = auth if str(auth or "").startswith("[") and "_" not in str(auth) else auth_of(auth)
    return wifi_row(mac, get("ssid"), auth, t, rssi, lat, lon, get("channel"), get("freq"), alt, acc)


def _decode(raw):
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _text_lines(path):
    with open(path, "rb") as f:
        head = f.read(4)
    encoding = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return open(path, "r", encoding=encoding, errors="replace", newline="")


def read_table(path, emit, meta, check):
    """A WiGLE CSV, Kismet's semicolon CSV, or any CSV/TSV whose columns name a MAC and a position."""
    f = _text_lines(path)
    try:
        first = f.readline()
        pre = None
        if first.startswith("WigleWifi") or first.startswith("WiGLE"):
            pre = first
            header_line = f.readline()
        else:
            header_line = first
        delim = max((";", "\t", ",", "|"), key=lambda d: header_line.count(d))
        header = next(csv.reader([header_line], delimiter=delim))
        cols = column_map(header)
        if "mac" not in cols:
            raise NotALog("no MAC address column")
        if pre:
            items = dict(p.split("=", 1) for p in next(csv.reader([pre])) if "=" in p)
            meta.update({"app": items.get("appRelease", ""), "model": items.get("model", ""),
                         "device": items.get("device", ""), "brand": items.get("brand", "")})
        reader = csv.DictReader(f, fieldnames=header, delimiter=delim)
        for i, rec in enumerate(reader):
            if i % 4096 == 0:
                check()
            r = row_from_record(rec, cols)
            if r is not None:
                emit(r)
    finally:
        f.close()


def read_json(path, emit, meta, check):
    """A JSON array of records, an object holding one, or JSON lines."""
    if Path(path).suffix.lower() == ".jsonl" or _looks_like_json_lines(path, check):
        return _read_json_lines(path, emit, check)
    check()
    with open(path, "rb") as stream:
        raw = stream.read(MAX_JSON_DOCUMENT + 1)
    if len(raw) > MAX_JSON_DOCUMENT:
        raise NotALog("JSON documents are limited to 64 MiB; use JSONL or CSV for larger logs")
    text = _decode(raw).strip()
    records = []
    try:
        data = json.loads(text)
        stack = [data]
        while stack and not records:
            d = stack.pop()
            if isinstance(d, list) and d and all(isinstance(x, dict) for x in d[:20]):
                records = d
            elif isinstance(d, dict):
                stack.extend(v for v in d.values() if isinstance(v, (list, dict)))
        if not records and isinstance(data, dict):
            records = [data]
    except ValueError:
        # Some exporters use .json for newline-separated records. The fallback
        # is also streaming and cannot retain a second copy of the document.
        del raw, text
        return _read_json_lines(path, emit, check)
    keys = set()
    for r in records[:200]:
        keys.update(_flat(r).keys())
    cols = column_map(keys)
    if "mac" not in cols:
        raise NotALog("no MAC address in it")
    for i, rec in enumerate(records):
        if i % 4096 == 0:
            check()
        r = row_from_record(_flat(rec), cols)
        if r is not None:
            emit(r)


def _looks_like_json_lines(path, check):
    """Recognize line records in .json without reading a whole nested document."""
    with _text_lines(path) as stream:
        first = None
        while True:
            check()
            line = stream.readline(MAX_JSON_LINE + 1)
            if not line or len(line) > MAX_JSON_LINE:
                return False
            if not line.strip():
                continue
            if first is not None:
                return True
            try:
                first = json.loads(line)
            except ValueError:
                return False
            if not isinstance(first, dict):
                return False


def _read_json_lines(path, emit, check):
    # Mapping per row supports exporters whose later records use different
    # fields, without retaining hundreds of potentially large sample records.
    @functools.lru_cache(maxsize=32)
    def columns(keys):
        return column_map(keys)

    identified = False
    with _text_lines(path) as stream:
        while True:
            check()
            line = stream.readline(MAX_JSON_LINE + 1)
            if not line:
                break
            if len(line) > MAX_JSON_LINE:
                raise NotALog("a JSONL record exceeds the 1 MiB character limit")
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            flat = _flat(item)
            cols = columns(tuple(flat))
            if "mac" not in cols:
                continue
            identified = True
            record = row_from_record(flat, cols)
            if record is not None:
                emit(record)
    if not identified:
        raise NotALog("no MAC address in it")


def _flat(rec, prefix=""):
    """{'gps': {'lat': 1}} -> {'lat': 1}: nested fields count by their own name; the first one wins."""
    out = {}
    if not isinstance(rec, dict):
        return out
    for k, v in rec.items():
        if isinstance(v, dict):
            for k2, v2 in _flat(v).items():
                out.setdefault(k2, v2)
        else:
            out.setdefault(k, v)
    return out


# Kismet
def _find(obj, key, depth=0):
    if depth > 6:
        return None
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            if isinstance(v, (dict, list)):
                got = _find(v, key, depth + 1)
                if got not in (None, "", 0):
                    return got
    elif isinstance(obj, list):
        for v in obj[:64]:
            got = _find(v, key, depth + 1)
            if got not in (None, "", 0):
                return got
    return None


# Kismet's dot11 crypt bits (kismet/dot11_parsers/dot11_ie.h and phy_80211.h).
_KISMET_BITS = ((1 << 1, "WEP"), (1 << 6, "WPA"), (1 << 7, "PSK"), (1 << 9, "AES-CCM"), (1 << 11, "EAP"),
                (1 << 5, "TKIP"))


def _kismet_crypt(device):
    words = _find(device, "dot11.advertisedssid.crypt_string")
    if isinstance(words, str) and words:
        return words
    base = device.get("kismet.device.base.crypt")
    if isinstance(base, str) and base:
        return base
    bits = _find(device, "dot11.advertisedssid.crypt_set")
    if not isinstance(bits, int):
        bits = base if isinstance(base, int) else 0
    return " ".join(w for b, w in _KISMET_BITS if bits & b) or "None"


def read_kismet(path, emit, meta, check):
    con = _sqlite(path)
    try:
        tables = _tables(con)
        if "devices" not in tables:
            raise NotALog("a SQLite file without Kismet's devices table")
        meta.update({"app": "Kismet", "format": KISMET_DB})
        devices = {}
        for devmac, phy, dtype, blob, avg_lat, avg_lon, first, strongest in con.execute(
                "SELECT devmac, phyname, type, device, avg_lat, avg_lon, first_time, strongest_signal FROM devices"):
            check()
            phy = str(phy or "")
            dtype = str(dtype or "")
            if phy == "IEEE802.11":
                if "AP" not in dtype and "Ad-Hoc" not in dtype:
                    continue        # clients and probes: WiGLE keeps access points
                kind = "WIFI"
            elif "Bluetooth" in phy or "BTLE" in phy:
                kind = "BLE" if "BTLE" in dtype or "LE" in dtype.split() or "BTLE" in phy else "BT"
            else:
                continue
            try:
                dev = json.loads(blob) if blob else {}
            except (ValueError, TypeError):
                dev = {}
            mac = mac_of(devmac) or mac_of(dev.get("kismet.device.base.macaddr"))
            if mac is None:
                continue
            ssid = ""
            if kind == "WIFI":
                ssid = (_find(dev, "dot11.advertisedssid.ssid") or _find(dev, "dot11.device.last_beaconed_ssid")
                        or "")
            else:
                name = dev.get("kismet.device.base.name") or dev.get("kismet.device.base.commonname") or ""
                ssid = "" if mac_of(name) == mac else name
            info = {"kind": kind, "ssid": ssid if isinstance(ssid, str) else "",
                    "auth": auth_of(_kismet_crypt(dev)) if kind == "WIFI" else "",
                    "channel": num(dev.get("kismet.device.base.channel"), int),
                    "freq": freq_mhz(dev.get("kismet.device.base.frequency")),
                    "avg": (num(avg_lat), num(avg_lon)), "first": num(first), "best": num(strongest)}
            devices[mac] = info
        placed = 0
        if "packets" in tables:
            have = {r[1] for r in con.execute("PRAGMA table_info(packets)")}
            sig = "signal" if "signal" in have else "NULL"
            fq = "frequency" if "frequency" in have else "NULL"
            alt = "alt" if "alt" in have else "NULL"
            thin = Thinner()
            for i, (ts, src, lat, lon, a, s, f) in enumerate(con.execute(
                    "SELECT ts_sec, sourcemac, lat, lon, %s, %s, %s FROM packets WHERE lat != 0 AND lon != 0 "
                    "ORDER BY ts_sec" % (alt, sig, fq))):
                if i % 8192 == 0:
                    check()
                mac = mac_of(src)
                info = devices.get(mac)
                if info is None or not good_place(lat, lon):
                    continue
                rssi = num(s) if s not in (None, 0) else None
                if not thin.keep(mac, ts, lat, lon, rssi):
                    continue
                placed += 1
                if info["kind"] == "WIFI":
                    emit(wifi_row(mac, info["ssid"], info["auth"], float(ts), rssi, lat, lon, info["channel"],
                                  freq_mhz(f) or info["freq"], num(a)))
                else:
                    emit(bt_row(mac, info["ssid"], float(ts), rssi, lat, lon, info["kind"], None, num(a)))
            seen = set(thin.last)
        else:
            seen = set()
        # Devices with no placed packet (or a log without packets): one row where Kismet placed them on average.
        for mac, info in devices.items():
            if mac in seen:
                continue
            lat, lon = info["avg"]
            if not good_place(lat, lon) or not info["first"]:
                continue
            if info["kind"] == "WIFI":
                emit(wifi_row(mac, info["ssid"], info["auth"], info["first"], info["best"] or None, lat, lon,
                              info["channel"], info["freq"]))
            else:
                emit(bt_row(mac, info["ssid"], info["first"], info["best"] or None, lat, lon, info["kind"]))
    finally:
        con.close()


def _child_text(el, name):
    for c in el:
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def read_gpsxml_points(path, check):
    """{bssid: [(t, lat, lon, alt, signal)]} from a Kismet .gpsxml."""
    points = {}
    for i, (_, el) in enumerate(ET.iterparse(str(path), events=("end",))):
        if i % 8192 == 0:
            check()
        if _local(el.tag) != "gps-point":
            continue
        a = el.attrib
        mac = mac_of(a.get("bssid"))
        if mac and mac != "00:00:00:00:00:00" and a.get("bssid", "").upper() != "GP:SD:TR:AC:KL:OG":
            lat, lon = num(a.get("lat")), num(a.get("lon"))
            t = num(a.get("time-sec"))
            sig = num(a.get("signal_dbm") or a.get("signal"))
            if good_place(lat, lon) and t:
                points.setdefault(mac, []).append((t, lat, lon, num(a.get("alt")), sig if sig and sig < 0 else None))
        el.clear()
    return points


def read_netxml(path, emit, meta, check, siblings=()):
    meta.update({"app": "Kismet", "format": NETXML})
    gps = {}
    for s in siblings:
        if str(s).lower().endswith(".gpsxml"):
            gps.update(read_gpsxml_points(s, check))
    found = 0
    depth = 0
    for i, (event, el) in enumerate(ET.iterparse(str(path), events=("start", "end"))):
        tag = _local(el.tag)
        if tag not in ("wireless-network", "bluetooth-device"):
            continue
        if event == "start":
            depth += 1
            continue
        depth -= 1
        if depth or tag != "wireless-network":
            if not depth:
                el.clear()
            continue
        if i % 2048 == 0:
            check()
        if el.get("type", "infrastructure") not in ("infrastructure", "ad-hoc"):
            el.clear()
            continue
        mac = mac_of(_child_text(el, "BSSID"))
        if mac is None:
            el.clear()
            continue
        ssid, crypts = "", []
        for s in el:
            if _local(s.tag) == "SSID":
                essid = _child_text(s, "essid")
                if essid and not ssid:
                    ssid = essid
                crypts += [(c.text or "") for c in s if _local(c.tag) == "encryption"]
        auth = auth_of(" ".join(crypts) + (" AD-HOC" if el.get("type") == "ad-hoc" else ""))
        channel = num(_child_text(el, "channel"), int)
        freq = num(_child_text(el, "freqmhz").split(" ")[0], int) if _child_text(el, "freqmhz") else None
        best = None
        for s in el:
            if _local(s.tag) == "snr-info":
                best = num(_child_text(s, "max_signal_dbm"))
        t = epoch_of(el.get("first-time"), utc=False)
        if mac in gps:
            for pt, lat, lon, alt, sig in gps[mac]:
                emit(wifi_row(mac, ssid, auth, pt, sig, lat, lon, channel, freq, alt))
                found += 1
        else:
            for s in el:
                if _local(s.tag) == "gps-info":
                    lat = num(_child_text(s, "peak-lat")) or num(_child_text(s, "avg-lat")) or \
                        num(_child_text(s, "min-lat"))
                    lon = num(_child_text(s, "peak-lon")) or num(_child_text(s, "avg-lon")) or \
                        num(_child_text(s, "min-lon"))
                    if good_place(lat, lon) and t:
                        emit(wifi_row(mac, ssid, auth, t, best if best and best < 0 else None, lat, lon, channel,
                                      freq))
                        found += 1
        el.clear()


def read_gpsxml(path, emit, meta, check):
    raise NotALog("a Kismet GPS track: import it together with its .netxml (pick both, or a folder or zip)")


_NETTXT_NET = re.compile(r"^Network \d+: BSSID ([0-9A-Fa-f:]{17})", re.M)


def read_nettxt(path, emit, meta, check):
    meta.update({"app": "Kismet", "format": NETTXT})
    # Kismet on Windows (and files copied through it) end lines with \r\n; "$" would leave the \r in every value.
    text = _decode(Path(path).read_bytes()).replace("\r\n", "\n").replace("\r", "\n")
    starts = [m.start() for m in _NETTXT_NET.finditer(text)] + [len(text)]
    for a, b in zip(starts, starts[1:]):
        check()
        block = text[a:b]
        mac = mac_of(_NETTXT_NET.match(block).group(1))
        field = lambda name: (re.search(r"^\s*%s\s*:\s*(.*)$" % re.escape(name), block, re.M) or [None, ""])[1].strip()
        ntype = field("Type").lower()
        if ntype and ntype not in ("infrastructure", "ad-hoc"):
            continue
        ssid = field("SSID").strip().strip('"')
        auth = auth_of(" ".join(re.findall(r"^\s*Encryption\s*:\s*(.*)$", block, re.M)))
        channel = num(field("Channel"), int)
        freq = num(field("Frequency").split(" ")[0], int) if field("Frequency") else None
        t = epoch_of(field("First").strip(), utc=False)
        peak = re.search(r"Peak Pos\s*:\s*Lat\s*(-?[\d.]+)\s*Lon\s*(-?[\d.]+)", block)
        avg = re.search(r"Avg Pos\s*:\s*AvgLat\s*(-?[\d.]+)\s*AvgLon\s*(-?[\d.]+)", block)
        pos = peak or avg
        if not pos:
            continue
        lat, lon = float(pos.group(1)), float(pos.group(2))
        sig = num(field("Max Signal") or field("Signal"))
        emit(wifi_row(mac, ssid, auth, t, sig if sig and sig < 0 else None, lat, lon, channel, freq))


# NetStumbler
def _filetime(v):
    return v / 1e7 - 11644473600.0 if v else None


_NS_TAIL = ("name", "channels", "lastchannel", "ip", "sigrate", "mask", "apflags", "ies")


def _ns1_parse(data, tail):
    """Every access point of an .ns1, reading `tail` optional fields after each one's samples. Raises
    struct.error or ValueError when the guess about the version's fields is wrong."""
    if data[:4] != b"NetS":
        raise NotALog("not a NetStumbler file")
    version, count = struct.unpack_from("<II", data, 4)
    pos = 12
    aps = []
    for _ in range(count):
        n = data[pos]
        ssid = data[pos + 1:pos + 1 + n].decode("latin-1", errors="replace")
        pos += 1 + n
        bssid = data[pos:pos + 6]
        pos += 6
        max_sig, min_noise, max_snr, flags, interval = struct.unpack_from("<iiiII", data, pos)
        pos += 20
        first, last = struct.unpack_from("<QQ", data, pos)
        pos += 16
        best_lat, best_lon = struct.unpack_from("<dd", data, pos)
        pos += 16
        (dcount,) = struct.unpack_from("<I", data, pos)
        pos += 4
        if dcount > 10 ** 7:
            raise ValueError("bad count")
        samples = []
        for _ in range(dcount):
            ft, sig, noise, source = struct.unpack_from("<Qiii", data, pos)
            pos += 20
            if source == 1:
                lat, lon, alt, sats, speed, track, magvar, hdop = struct.unpack_from("<dddIdddd", data, pos)
                pos += 60
                samples.append((_filetime(ft), sig, lat, lon, alt))
            elif source != 0:
                raise ValueError("bad location source")
        ies = b""
        for field in tail:
            if field == "name":
                pos += 1 + data[pos]
            elif field == "channels":
                pos += 8
            elif field in ("lastchannel", "ip", "apflags"):
                pos += 4
            elif field == "sigrate":
                pos += 12
            elif field == "mask":
                pos += 8
            elif field == "ies":
                (ielen,) = struct.unpack_from("<I", data, pos)
                pos += 4
                ies = data[pos:pos + ielen]
                pos += ielen
        if pos > len(data):
            raise ValueError("past the end")
        aps.append({"ssid": ssid, "bssid": ":".join("%02x" % b for b in bssid), "flags": flags,
                    "first": _filetime(first), "best": (best_lat, best_lon), "max": max_sig, "samples": samples,
                    "ies": ies})
    if pos != len(data):
        raise ValueError("left over")
    return version, aps


def _ns1_security(flags, ies):
    words = []
    i = 0
    while i + 2 <= len(ies):
        eid, n = ies[i], ies[i + 1]
        body = ies[i + 2:i + 2 + n]
        if eid == 48:
            words.append("WPA2")
            if b"\x00\x0f\xac\x08" in body:
                words.append("SAE")
            if b"\x00\x0f\xac\x01" in body[8:]:
                words.append("EAP")
        elif eid == 221 and body[:4] == b"\x00\x50\xf2\x01":
            words.append("WPA")
        i += 2 + n
    if not words and flags & 0x0010:
        words.append("WEP")
    if flags & 0x0002:
        words.append("AD-HOC")
    return auth_of(" ".join(words) or "Open", privacy=bool(flags & 0x0010))


def read_ns1(path, emit, meta, check):
    data = Path(path).read_bytes()
    meta.update({"app": "NetStumbler", "format": NS1})
    last_error = None
    for k in range(len(_NS_TAIL), -1, -1):
        try:
            version, aps = _ns1_parse(data, _NS_TAIL[:k])
            break
        except (struct.error, ValueError, IndexError) as exc:
            if isinstance(exc, NotALog):
                raise
            last_error = exc
    else:
        raise NotALog("an .ns1 file this reader does not understand (%s)" % last_error)
    for ap in aps:
        check()
        mac = mac_of(ap["bssid"])
        auth = _ns1_security(ap["flags"], ap["ies"])
        placed = False
        for t, sig, lat, lon, alt in ap["samples"]:
            if good_place(lat, lon) and t:
                rssi = sig if sig < 0 else (sig - 149 if sig > 0 else None)
                emit(wifi_row(mac, ap["ssid"], auth, t, rssi, lat, lon, alt=alt))
                placed = True
        lat, lon = ap["best"]
        if not placed and good_place(lat, lon) and ap["first"]:
            emit(wifi_row(mac, ap["ssid"], auth, ap["first"], ap["max"] if ap["max"] < 0 else None, lat, lon))


_WISCAN = re.compile(r"^([NS])\s*([\d.]+)\s+([EW])\s*([\d.]+)\s+\(\s?(.*?)\s?\)\s+(\S+)\s+\(\s*([0-9A-Fa-f:]{17})\s*\)"
                     r"\s+(\d{1,2}:\d{2}:\d{2})\s*\(GMT\)\s+\[\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\]"
                     r"(?:\s+#\s*\(\s?(.*?)\s?\))?(?:\s+([0-9A-Fa-f]+))?(?:\s+([0-9A-Fa-f]+))?(?:\s+(\d+))?"
                     r"(?:\s+(\d+))?(?:\s+(\d+))?")


def read_wiscan(path, emit, meta, check):
    meta.update({"app": "NetStumbler", "format": WISCAN})
    day = None
    last_secs = None
    for i, line in enumerate(_text_lines(path)):
        if i % 4096 == 0:
            check()
        line = line.rstrip("\r\n")
        if line.startswith("#"):
            m = re.search(r"\$DateGMT:\s*(\d{4}-\d{2}-\d{2})", line)
            if m:
                day = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%d"))
                last_secs = None
            continue
        m = _WISCAN.match(line)
        if not m or day is None:
            continue
        lat = float(m.group(2)) * (-1 if m.group(1) == "S" else 1)
        lon = float(m.group(4)) * (-1 if m.group(3) == "W" else 1)
        hh, mm, ss = (int(x) for x in m.group(8).split(":"))
        secs = hh * 3600 + mm * 60 + ss
        if last_secs is not None and secs < last_secs - 43200:
            day += 86400            # past midnight
        last_secs = secs
        flags = int(m.group(13), 16) if m.group(13) else 0
        sig = int(m.group(10))
        channel = int(m.group(17)) if m.group(17) else None
        if channel is None and m.group(14):
            bits = int(m.group(14), 16)
            channel = next((c for c in range(1, 15) if bits & (1 << c)), None)
        typ = m.group(6).upper()
        auth = auth_of("WEP" if flags & 0x0010 else "Open", privacy=bool(flags & 0x0010)) if typ != "AD-HOC" \
            else auth_of("AD-HOC" + (" WEP" if flags & 0x10 else ""))
        emit(wifi_row(mac_of(m.group(7)), m.group(5), auth, float(day + secs), sig - 149 if sig > 0 else None, lat,
                      lon, channel))


# GPX and KML
_PAIR = re.compile(r"([A-Za-z][A-Za-z .\-/]{0,24}?)\s*[:=]\s*([^<>\n\r|;]+?)(?=(?:<br\s*/?>|\n|\r|\||;|$|,\s*[A-Z][a-z]+\s*:))",
                   re.I)


def _record_of(el):
    """Every child field of a waypoint or placemark, plus 'Key: value' pairs written into its description."""
    rec = {}
    for c in el.iter():
        if c is el:
            continue
        tag = _local(c.tag)
        text = (c.text or "").strip()
        if text and tag not in rec:
            rec[tag] = text
        if tag in ("desc", "description", "cmt") and text:
            for k, v in _PAIR.findall(re.sub(r"<[^>]+>", "\n", text)):
                rec.setdefault(k.strip(), v.strip())
    for k, v in el.attrib.items():
        rec.setdefault(k, v)
    return rec


def read_xml_points(path, emit, meta, check, kind=GPX):
    meta.update({"format": kind})
    count = 0
    for i, (_, el) in enumerate(ET.iterparse(str(path), events=("end",))):
        tag = _local(el.tag)
        if tag not in ("wpt", "Placemark", "trkpt"):
            continue
        if i % 2048 == 0:
            check()
        rec = _record_of(el)
        name = rec.get("name", "")
        blob = " ".join(str(v) for v in rec.values())
        mac = None
        for key in ("MAC", "mac", "BSSID", "bssid", "Mac", "MacAddress"):
            mac = mac or mac_of(rec.get(key))
        mac = mac or mac_of(blob)
        if mac is None:
            el.clear()
            continue
        lat, lon = num(el.get("lat")), num(el.get("lon"))
        if lat is None and "coordinates" in rec:
            parts = rec["coordinates"].replace("\n", " ").split()[0].split(",")
            if len(parts) >= 2:
                lon, lat = num(parts[0]), num(parts[1])
        cols = column_map(rec.keys())
        r = dict(rec)
        if lat is not None:
            r["__lat"], r["__lon"] = lat, lon
            cols["lat"], cols["lon"] = "__lat", "__lon"
        r["__mac"] = mac
        cols["mac"] = "__mac"
        if "ssid" not in cols or mac_of(r.get(cols["ssid"])) == mac:
            r["__ssid"] = "" if mac_of(name) == mac else name
            cols["ssid"] = "__ssid"
        if "time" not in cols:
            for k in ("when", "TimeStamp"):
                if k in rec:
                    cols["time"] = k
        if "auth" not in cols:
            m = re.search(r"\b(WPA3|WPA2|WPA|WEP|OWE|Open|None)\b", blob, re.I)
            if m:
                r["__auth"] = m.group(1)
                cols["auth"] = "__auth"
        row = row_from_record(r, cols)
        if row is not None:
            emit(row)
            count += 1
        el.clear()


# Apple
def read_apple(path, emit, meta, check):
    con = _sqlite(path)
    try:
        meta.update({"app": "Apple location cache", "format": APPLE})
        for i, (mac, ts, lat, lon, acc) in enumerate(con.execute(
                "SELECT MAC, Timestamp, Latitude, Longitude, HorizontalAccuracy FROM WifiLocation")):
            if i % 8192 == 0:
                check()
            m = mac_of(mac)
            if m and ts:
                emit(wifi_row(m, "", "", float(ts) + 978307200.0, None, lat, lon, acc=num(acc)))
    finally:
        con.close()


# Biscuit
BISCUIT_APP_ID = 0x42534442      # "BSDB"


def _sqlite(path):
    """Read-only, and never touching the file (a backup on a USB stick or a phone stays as it was)."""
    where = Path(path).resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", where):
        where = "/" + where                     # file:///C:/Users/... on Windows
    return sqlite3.connect("file:%s?mode=ro&immutable=1" % quote(where, safe="/:"), uri=True,
                           check_same_thread=False)


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(con, table):
    return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]


def _json(blob):
    if blob is None:
        return {}
    try:
        got = json.loads(blob if isinstance(blob, str) else bytes(blob).decode("utf-8", errors="replace"))
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


def is_biscuit(con):
    try:
        if con.execute("PRAGMA application_id").fetchone()[0] == BISCUIT_APP_ID:
            return True
        return {"backup_manifest", "sessions", "observations"} <= _tables(con)
    except sqlite3.Error:
        return False


def _session_indexed(con, table):
    for row in con.execute("PRAGMA index_list(%s)" % table):
        cols = [r[2] for r in con.execute("PRAGMA index_info(%s)" % json.dumps(row[1]))]
        if cols and cols[0] == "session_id":
            return True
    return False


def biscuit_drives(path):
    """The drives in a Biscuit backup: [{id, name, start, end, wifi, bluetooth, header}], oldest first."""
    con = _sqlite(path)
    try:
        if not is_biscuit(con):
            raise NotALog("not a Biscuit backup")
        return _biscuit_drives(con)
    finally:
        con.close()


def _biscuit_drives(con):
    cols = set(_columns(con, "sessions"))
    pick = ["id", "start_time", "end_time"] + [c for c in ("header", "summary", "visible", "lifecycle") if c in cols]
    out = []
    for row in con.execute("SELECT %s FROM sessions ORDER BY start_time" % ", ".join(pick)):
        d = dict(zip(pick, row))
        if "visible" in d and d["visible"] is not None and not d["visible"]:
            continue
        header, summary = _json(d.get("header")), _json(d.get("summary"))
        out.append({"id": str(d["id"]), "name": header.get("name") or summary.get("name") or "",
                    "start": num(d.get("start_time")), "end": num(d.get("end_time")),
                    "wifi": summary.get("wifiCount"), "bluetooth": summary.get("btCount"), "header": header,
                    "summary": summary})
    return out


def _biscuit_devices(con):
    """{session id: 'MyBiscuit'}: the Biscuit that made each drive, when the backup says."""
    out = {}
    if "capture_sources" not in _tables(con):
        return out
    cols = _columns(con, "capture_sources")
    if "session_id" not in cols or "payload" not in cols:
        return out
    for sid, payload in con.execute("SELECT session_id, payload FROM capture_sources"):
        name = _json(payload).get("deviceName")
        if name and sid not in out:
            out[str(sid)] = str(name)
    return out


_BISCUIT_OBS = ("namespace", "identity_key", "original_identifier", "timestamp", "rssi", "latitude", "longitude",
                "altitude", "accuracy", "name", "security", "channel", "manufacturer", "captured_frequency_mhz")
_BISCUIT_CELL = ("identity_key", "network_key", "timestamp", "rssi", "latitude", "longitude", "altitude",
                 "accuracy", "technology", "operator_name", "mcc", "mnc", "area_code", "cell_id", "channel")


def _biscuit_rows(r, excluded):
    """One observation row of a Biscuit backup to a WiGLE row."""
    space = str(r.get("namespace") or "wifi").lower()
    key = str(r.get("identity_key") or "").upper()
    mac = mac_of(r.get("identity_key")) or mac_of(r.get("original_identifier"))
    if mac is None or mac.upper() in excluded or key in excluded:
        return None
    t, lat, lon = num(r.get("timestamp")), num(r.get("latitude")), num(r.get("longitude"))
    rssi, alt, acc = num(r.get("rssi")), num(r.get("altitude")), num(r.get("accuracy"))
    if space.startswith("blue"):
        m = r.get("manufacturer")
        mf = None
        if m not in (None, ""):
            try:
                mf = int(str(m), 16)
            except ValueError:
                mf = None
        return bt_row(mac, r.get("name") or "", t, rssi, lat, lon, "BLE", mf, alt, acc)
    return wifi_row(mac, r.get("name") or "", auth_of(r.get("security")), t, rssi, lat, lon, r.get("channel"),
                    r.get("captured_frequency_mhz"), alt, acc)


def _biscuit_cell(r):
    key = r.get("network_key") or r.get("identity_key")
    if not key and r.get("mcc"):
        key = "%s%s_%s_%s" % (r.get("mcc"), r.get("mnc"), r.get("area_code"), r.get("cell_id"))
    if not key:
        return None
    return cell_row(str(key), r.get("operator_name") or "", r.get("technology"), num(r.get("timestamp")),
                    num(r.get("rssi")), num(r.get("latitude")), num(r.get("longitude")), num(r.get("channel"), int),
                    num(r.get("altitude")), num(r.get("accuracy")))


def import_biscuit(path, root, index, progress, check, original=None, checkpoint=None):
    """Each drive of a Biscuit backup not imported before becomes one log. Returns (logs, skipped, already)."""
    con = _sqlite(path)
    out_dir = folder(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    stage = tempfile.TemporaryDirectory(prefix=".biscuit-", dir=out_dir)
    logs, skipped, already = [], [], []
    already_paths = []
    committed = []
    original_files, original_sessions = dict(index["files"]), dict(index["biscuit"])
    try:
        con.execute("PRAGMA cache_size=-4096")
        con.execute("PRAGMA temp_store=FILE")

        def interrupted():
            try:
                check()
                return 0
            except Cancelled:
                return 1

        con.set_progress_handler(interrupted, 10000)
        if not is_biscuit(con):
            raise NotALog("not a Biscuit backup")
        tables = _tables(con)
        drives = _biscuit_drives(con)
        devices = _biscuit_devices(con)
        have = index["biscuit"]
        todo = []
        for d in drives:
            f = have.get(d["id"])
            if f and (out_dir / f).exists():
                already.append(d["name"] or d["id"])
                already_paths.append(out_dir / f)
            else:
                todo.append(d)
        if not todo:
            return logs, skipped, already, already_paths
        obs_cols = [c for c in _BISCUIT_OBS if c in set(_columns(con, "observations"))]
        cell_cols = ([c for c in _BISCUIT_CELL if c in set(_columns(con, "cell_observations"))]
                     if "cell_observations" in tables else [])
        private = {}
        if "privacy_facts" in tables and {"session_id", "identity_key"} <= set(_columns(con, "privacy_facts")):
            # What the person kept out of each drive (their own phone, car, home …) stays out here too.
            for sid, key in con.execute("SELECT session_id, identity_key FROM privacy_facts"):
                private.setdefault(str(sid), set()).add(str(key).upper())
        def session_reader(table, columns):
            fields = ", ".join(columns)
            if _session_indexed(con, table):
                return lambda sid: con.execute("SELECT %s FROM %s WHERE session_id=?" % (fields, table), (sid,))
            # Old backups can lack a session index. Sort once on disk instead
            # of retaining every drive's open compressor and identity set.
            cursor = con.execute("SELECT session_id,%s FROM %s ORDER BY session_id" % (fields, table))
            pending = [cursor.fetchone()]

            def read(sid):
                skipped_rows = 0
                while pending[0] is not None and str(pending[0][0]) < sid:
                    if skipped_rows % 8192 == 0:
                        check()
                    skipped_rows += 1
                    pending[0] = cursor.fetchone()
                while pending[0] is not None and str(pending[0][0]) == sid:
                    value = pending[0][1:]
                    pending[0] = cursor.fetchone()
                    yield value

            return read

        read_observations = session_reader("observations", obs_cols)
        read_cells = session_reader("cell_observations", cell_cols) if cell_cols else None
        total = sum(max(1, (d["wifi"] or 0) + (d["bluetooth"] or 0)) for d in todo)
        done = 0
        for n, d in enumerate(sorted(todo, key=lambda drive: drive["id"])):
            check()
            sid = d["id"]
            progress("Biscuit drive %d of %d: %s" % (n + 1, len(todo), d["name"] or sid[:8]), done / total)
            h = d["header"]
            excluded = {str(m).upper() for m in (h.get("preflightExcludedWifiBSSIDs") or []) +
                        (h.get("preflightExcludedBluetoothMACs") or [])} | private.get(d["id"], set())
            meta = {"app": "Biscuit Manager", "format": BISCUIT, "model": "Biscuit",
                    "device": devices.get(d["id"], "Biscuit"), "brand": "Biscuit", "drive": d["name"],
                    "from": original or Path(path).name, "session": d["id"]}
            w = Writer(stage.name, "biscuit", meta)
            w.excluded = excluded
            target = None
            try:
                for i, row in enumerate(read_observations(sid)):
                    if i % 8192 == 0:
                        check()
                    r = _biscuit_rows(dict(zip(obs_cols, row)), excluded)
                    if r is not None:
                        w.add(r)
                if read_cells is not None:
                    for i, row in enumerate(read_cells(sid)):
                        if i % 8192 == 0:
                            check()
                        r = _biscuit_cell(dict(zip(cell_cols, row)))
                        if r is not None:
                            w.add(r)
                check()
                target = w.finish()
                if target is None:
                    skipped.append((d["name"] or sid, "no supported observations"))
                else:
                    entry = dict(w.meta, format=BISCUIT, imported=time.time(), **w.facts())
                    logs.append(dict(entry, path=target, name=target.name))
            except BaseException:
                w.discard()
                raise
            done += max(1, (d["wifi"] or 0) + (d["bluetooth"] or 0))
        order = {d["id"]: i for i, d in enumerate(drives)}
        logs.sort(key=lambda item: order[item["session"]])
        check()
        # Until every session is complete, even finished compressed logs stay
        # hidden from library discovery. Cancel leaves no half-imported backup.
        for item in logs:
            staged = item["path"]
            stem = staged.name[:-len(SUFFIX)]
            target, suffix = out_dir / staged.name, 0
            while target.exists():
                suffix += 1
                target = out_dir / ("%s-%d%s" % (stem, suffix, SUFFIX))
            os.replace(staged, target)
            committed.append(target)
            item.update(path=target, name=target.name)
            entry = {key: value for key, value in item.items() if key not in ("path", "name")}
            index["files"][target.name] = entry
            index["biscuit"][item["session"]] = target.name
        if checkpoint and logs:
            checkpoint()
    except sqlite3.OperationalError:
        check()  # Translate a canceled SQLite sort/query back to Cancelled.
        raise
    except BaseException:
        for target in committed:
            target.unlink(missing_ok=True)
        index["files"], index["biscuit"] = original_files, original_sessions
        raise
    finally:
        con.set_progress_handler(None, 0)
        con.close()
        stage.cleanup()
    return logs, skipped, already, already_paths


# Telling formats apart
def sniff(path):
    """Which format a file is, from its first bytes (and its name only where the bytes cannot tell)."""
    p = Path(path)
    name = p.name.lower()
    with open(p, "rb") as f:
        head = f.read(8192)
    if head[:4] == b"PK\x03\x04" or head[:4] == b"PK\x05\x06":
        return ARCHIVE
    if head[:2] == b"\x1f\x8b" or head[:3] == b"BZh" or head[:6] == b"\xfd7zXZ\x00":
        return ARCHIVE
    if len(head) > 262 and head[257:262] == b"ustar":
        return ARCHIVE
    if head[:4] == b"NetS":
        return NS1
    if head[:16] == b"SQLite format 3\x00":
        try:
            con = _sqlite(p)
            try:
                if is_biscuit(con):
                    return BISCUIT
                tables = _tables(con)
            finally:
                con.close()
        except sqlite3.Error:
            raise NotALog("a SQLite file that could not be opened")
        if "devices" in tables and ("packets" in tables or "KISMET" in tables):
            return KISMET_DB
        if "WifiLocation" in tables:
            return APPLE
        raise NotALog("a SQLite database with no wardrive tables this app knows")
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = _decode(head)
    elif b"\x00" in head[:2048]:
        raise NotALog("a binary file this app does not read")
    else:
        text = head[:4096].decode("utf-8", errors="replace").lstrip("\ufeff")
    low = text.lower()
    if text.startswith("WigleWifi") or text.startswith("WiGLE"):
        return WIGLE
    if "<detection-run" in low or "<wireless-network" in low:
        return NETXML
    if "<gps-run" in low or "<gps-point" in low:
        return GPSXML
    if "<gpx" in low:
        return GPX
    if "<kml" in low:
        return KML
    if "$creator: network stumbler" in low or "wi-scan" in low or name.endswith(".wiscan"):
        return WISCAN
    if re.search(r"^Network \d+: BSSID", text, re.M):
        return NETTXT
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return JSON_LOG
    first = text.splitlines()[0] if text else ""
    if first.startswith("Network;NetType;"):
        return KISMET_CSV
    if any(d in first for d in (",", ";", "\t", "|")):
        return CSV_LOG
    raise NotALog("not a wardrive log this app knows")


READERS = {GPSXML: read_gpsxml, WIGLE: read_table, KISMET_CSV: read_table, CSV_LOG: read_table, JSON_LOG: read_json,
           KISMET_DB: read_kismet, NETTXT: read_nettxt, NS1: read_ns1, WISCAN: read_wiscan, APPLE: read_apple,
           GPX: lambda p, e, m, c: read_xml_points(p, e, m, c, GPX),
           KML: lambda p, e, m, c: read_xml_points(p, e, m, c, KML)}
SOURCE_WORDS = {WIGLE: "wigle", KISMET_DB: "kismet", NETXML: "kismet", NETTXT: "kismet", KISMET_CSV: "kismet",
                NS1: "netstumbler", WISCAN: "netstumbler", GPX: "gpx", KML: "kml", APPLE: "apple", CSV_LOG: "import",
                JSON_LOG: "import", BISCUIT: "biscuit"}


def _fingerprint(path):
    """A file's SHA-256 (of its first and last 32 MB and its size, for very large ones)."""
    h = hashlib.sha256()
    size = Path(path).stat().st_size
    with open(path, "rb") as f:
        if size <= 256 * 1024 * 1024:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        else:
            h.update(f.read(32 << 20))
            f.seek(size - (32 << 20))
            h.update(f.read(32 << 20))
            h.update(str(size).encode())
    return h.hexdigest()


# Archives
def _unpack(path, into, depth, check):
    """The files inside an archive (zip, gzip, bzip2, xz, tar), written under into. Returns [(path, inner name)]."""
    p = Path(path)
    with open(p, "rb") as f:
        head = f.read(512)
    out = []
    into.mkdir(parents=True, exist_ok=True)

    def room(need):
        free = shutil.disk_usage(into).free
        if need > free - MIN_UNPACK_FREE:
            raise OSError("not enough free disk space to unpack %s (needs %s)" % (p.name, _size_words(need)))

    if head[:2] == b"PK":
        with zipfile.ZipFile(p) as z:
            members = [m for m in z.infolist() if not m.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise NotALog("an archive with too many files")
            room(sum(m.file_size for m in members))
            for i, m in enumerate(members):
                check()
                inner = m.filename.replace("\\", "/")
                if "__MACOSX/" in inner or Path(inner).name.startswith("._"):
                    continue
                target = _inside(into, inner, i)
                with z.open(m) as src, open(target, "wb") as dst:
                    _copy(src, dst, check)
                out.append((target, inner))
        return out
    if len(head) > 262 and head[257:262] == b"ustar" or _is_compressed_tar(p, head):
        with tarfile.open(p, "r:*") as t:
            members = []
            for number, member in enumerate(t):
                check()
                if number >= MAX_MEMBERS:
                    raise NotALog("an archive with too many entries")
                if member.isfile():
                    members.append(member)
            room(sum(m.size for m in members))
            for i, m in enumerate(members):
                check()
                target = _inside(into, m.name, i)
                src = t.extractfile(m)
                if src is None:
                    continue
                with src, open(target, "wb") as dst:
                    _copy(src, dst, check)
                out.append((target, m.name))
        return out
    opener = gzip.open if head[:2] == b"\x1f\x8b" else bz2.open if head[:3] == b"BZh" else lzma.open
    inner = p.name
    for ext in (".gz", ".tgz", ".bz2", ".xz", ".gzip"):
        if inner.lower().endswith(ext):
            inner = inner[:-len(ext)] + (".tar" if ext == ".tgz" else "")
            break
    target = into / "00000" / (inner or "log")
    target.parent.mkdir(parents=True, exist_ok=True)
    room(p.stat().st_size * 4)
    with opener(p, "rb") as src, open(target, "wb") as dst:
        _copy(src, dst, check)
    return [(target, inner)]


def _inside(into, inner, i):
    """Where an archive member goes: its own folders kept (so a .netxml finds its .gpsxml), never outside into."""
    parts = [x for x in str(inner).replace("\\", "/").split("/") if x not in ("", ".", "..")]
    parts = [re.sub(r"[^\w.\- ]", "_", x)[:120] for x in parts] or ["file%d" % i]
    target = into.joinpath(*parts)
    if target.exists():
        target = target.with_name("%d-%s" % (i, target.name))
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _is_compressed_tar(p, head):
    if head[:2] != b"\x1f\x8b" and head[:3] != b"BZh" and head[:6] != b"\xfd7zXZ\x00":
        return False
    try:
        opener = gzip.open if head[:2] == b"\x1f\x8b" else bz2.open if head[:3] == b"BZh" else lzma.open
        with opener(p, "rb") as f:
            block = f.read(512)
        return len(block) > 262 and block[257:262] == b"ustar"
    except (OSError, EOFError, lzma.LZMAError):
        return False


def _copy(src, dst, check):
    remaining = 0
    while True:
        check()
        block = src.read(1 << 20)
        if not block:
            break
        if remaining <= 0:
            # Compressed streams may expand far beyond their preflight estimate,
            # and another process may consume space during a large extraction.
            free = shutil.disk_usage(Path(dst.name).parent).free
            if free < MIN_UNPACK_FREE + UNPACK_SPACE_INTERVAL:
                raise OSError("not enough free disk space to continue unpacking")
            remaining = UNPACK_SPACE_INTERVAL
        dst.write(block)
        remaining -= len(block)


def _size_words(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%d %s" % (n, unit) if unit == "bytes" else "%.1f %s" % (n, unit)
        n /= 1024.0


SKIP_NAMES = re.compile(r"^(creds|credentials|passwords?|totp|security|medical|secrets?)\.(csv|dat|txt|json)$",
                        re.I)


def _gather(paths, scratch, check, progress):
    """Every file to read from what was picked: folders walked, archives unpacked (nested too).
    Returns [(path, shown name)], [(shown name, why)]."""
    files, skipped = [], []
    queue = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            for q in sorted(p.rglob("*")):
                if q.is_file() and not q.name.startswith("."):
                    queue.append((q, str(q.relative_to(p.parent)), 0))
        else:
            queue.append((p, p.name, 0))
    n = 0
    while queue:
        check()
        path, shown, depth = queue.pop(0)
        if SKIP_NAMES.search(Path(shown.split("›")[-1].strip().replace("\\", "/")).name):
            continue            # never read a device's saved passwords or keys
        try:
            kind = sniff(path)
        except NotALog as exc:
            skipped.append((shown, str(exc)))
            continue
        except OSError as exc:
            skipped.append((shown, exc.strerror or str(exc)))
            continue
        if kind == ARCHIVE:
            if depth >= MAX_DEPTH:
                skipped.append((shown, "archives nested too deep"))
                continue
            n += 1
            progress("Unpacking %s" % Path(shown).name, None)
            try:
                inner = _unpack(path, scratch / ("a%04d" % n), depth, check)
            except (OSError, EOFError, zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, NotALog) as exc:
                skipped.append((shown, "could not unpack: %s" % (getattr(exc, "strerror", None) or exc)))
                continue
            for q, inner_name in inner:
                queue.append((q, "%s › %s" % (shown, inner_name), depth + 1))
            continue
        files.append((path, shown, kind))
    return files, skipped


class Result:
    def __init__(self):
        self.logs = []          # [{path, name, format, rows, wifi, bluetooth, cells, start, end, ...}]
        self.skipped = []       # [(file, why)]
        self.already = []       # [file or drive]: imported before
        self.already_paths = []  # [Path]: the logs those became the first time

    @property
    def rows(self):
        return sum(l["rows"] for l in self.logs)

    def words(self):
        """One line for a toast."""
        if not self.logs:
            if self.already:
                return "Already imported: %s" % (self.already[0] if len(self.already) == 1 else
                                                 "all %d" % len(self.already)) + \
                    (" · %d left out" % len(self.skipped) if self.skipped else "")
            if self.skipped:
                return "Nothing imported: %s, %s" % (Path(self.skipped[0][0]).name, self.skipped[0][1])
            return "Nothing to import"
        formats = sorted({l["format"] for l in self.logs})
        n = len(self.logs)
        text = "Imported {} log{} ({}): {:,} sightings".format(n, "" if n == 1 else "s", ", ".join(formats),
                                                                self.rows)
        if n == 1:          # across several logs the same device counts once a log: say it only for one
            text += " of {:,} Wi-Fi and {:,} Bluetooth devices".format(self.logs[0]["wifi"],
                                                                       self.logs[0]["bluetooth"])
        if self.already:
            text += " · %d already there" % len(self.already)
        if self.skipped:
            text += " · %d left out" % len(self.skipped)
        return text


def import_paths(paths, root, progress=None, cancel=None):
    """Import every log in paths (files, folders or archives) into root's library. Returns a Result.
    progress(text, fraction or None); cancel: a threading.Event that stops it (nothing half-written is kept)."""
    progress = progress or (lambda *a: None)

    def check():
        if cancel is not None and cancel.is_set():
            raise Cancelled()

    result = Result()
    out_dir = folder(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=".unpack-", dir=str(out_dir)))
    try:
        progress("Looking at what was picked", 0.0)
        files, skipped = _gather(paths, scratch, check, progress)
        result.skipped.extend(skipped)
        by_stem = {}
        for path, shown, kind in files:
            by_stem.setdefault((str(Path(path).parent), Path(path).name.split(".")[0]), []).append(path)
        with _index_lock:
            index = load_index(root)
        for i, (path, shown, kind) in enumerate(files):
            check()
            frac = i / max(1, len(files))
            progress("Reading %s" % Path(shown).name, frac)
            if kind == GPSXML:
                stem = (str(Path(path).parent), Path(path).name.split(".")[0])
                if any(sniff_safe(q) == NETXML for q in by_stem.get(stem, [])):
                    continue        # read with its .netxml
            try:
                if kind == BISCUIT:
                    span = lambda text, f: progress(text, None if f is None else frac + f / max(1, len(files)))

                    def checkpoint():
                        with _index_lock:
                            merged = load_index(root)
                            merged["files"].update(index["files"])
                            merged["biscuit"].update(index["biscuit"])
                            save_index(root, merged)

                    logs, skip, already, there = import_biscuit(path, root, index, span, check,
                                                                original=Path(shown).name, checkpoint=checkpoint)
                    result.logs.extend(logs)
                    result.skipped.extend(skip)
                    result.already.extend(already)
                    result.already_paths.extend(there)
                    with _index_lock:
                        index = load_index(root)
                    continue
                key = _fingerprint(path)
                known = index["sources"].get(key)
                if known and any((out_dir / f).exists() for f in known.get("files", [])):
                    result.already.append(Path(shown).name)
                    result.already_paths.extend(out_dir / f for f in known["files"] if (out_dir / f).exists())
                    continue
                meta = {"format": kind, "from": Path(shown).name}
                w = Writer(out_dir, SOURCE_WORDS.get(kind, "import"), meta)
                try:
                    if kind == NETXML:
                        stem = (str(Path(path).parent), Path(path).name.split(".")[0])
                        read_netxml(path, w.add, w.meta, check, siblings=by_stem.get(stem, []))
                    else:
                        READERS[kind](path, w.add, w.meta, check)
                    check()
                    target = w.finish()
                except BaseException:
                    w.discard()
                    raise
                if target is None:
                    result.skipped.append((shown, "no supported observations"))
                    continue
                entry = dict(w.meta, format=kind, imported=time.time(), **w.facts())
                try:
                    with _index_lock:
                        merged = load_index(root)
                        merged["files"][target.name] = entry
                        merged["sources"][key] = {"name": Path(shown).name, "files": [target.name]}
                        save_index(root, merged)
                        index = merged
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
                result.logs.append(dict(entry, path=target, name=target.name))
            except Cancelled:
                raise
            except NotALog as exc:
                result.skipped.append((shown, str(exc)))
            except (OSError, ValueError, KeyError, IndexError, struct.error, csv.Error, ET.ParseError,
                    sqlite3.Error, EOFError, zipfile.BadZipFile, lzma.LZMAError, UnicodeError) as exc:
                result.skipped.append((shown, getattr(exc, "strerror", None) or str(exc) or
                                       exc.__class__.__name__))
        progress("Done", 1.0)
        return result
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def is_wigle(path):
    """A WiGLE CSV, plain or gzipped, that Analyze can read as it is (no import needed)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
        opener = gzip.open if head[:2] == b"\x1f\x8b" else open
        with opener(path, "rb") as f:
            text = f.read(4096).decode("utf-8", errors="replace").lstrip("\ufeff")
    except (OSError, EOFError):
        return False
    lines = text.splitlines()
    if not lines:
        return False
    header = lines[1] if lines[0].startswith("WigleWifi") and len(lines) > 1 else lines[0]
    return "MAC" in header.split(",") and "CurrentLatitude" in header.split(",")


def sniff_safe(path):
    try:
        return sniff(path)
    except (NotALog, OSError):
        return None
