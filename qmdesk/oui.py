"""Who made a radio: the manufacturer behind a MAC address prefix (OUI), and behind a Bluetooth company id.

The IEEE list is large and changes every week, so it is not shipped with the app. It is read from the copy most
Linux systems already have (Wireshark, nmap, arp-scan and ieee-data each install one), or from the copy that
Analyze > Vendors > "Get vendor list" saves in the app's data folder.
"""

import csv
import os
from pathlib import Path
import re
import threading
import urllib.request

DATA = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "quartermaster-desktop"
SAVED = DATA / "oui.csv"
IEEE_URL = "https://standards-oui.ieee.org/oui/oui.csv"
SYSTEM_LISTS = (
    "/usr/share/ieee-data/oui.csv", "/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.csv",
    "/var/lib/ieee-data/oui.txt", "/usr/share/wireshark/manuf", "/usr/share/nmap/nmap-mac-prefixes",
    "/usr/share/arp-scan/ieee-oui.txt", "/usr/share/misc/oui.txt",
)

# Bluetooth SIG company identifiers, as WiGLE's MfgrId column carries them. Only the common ones.
BT_COMPANIES = {6: "Microsoft", 76: "Apple", 89: "Nordic Semiconductor", 117: "Samsung", 135: "Garmin",
                158: "Bose", 224: "Google", 301: "Sony", 1177: "Ruuvi"}

RANDOM = "Private (random) address"
UNKNOWN = "Unknown vendor"
_HEX = re.compile(r"^[0-9A-Fa-f]{6}$")
_LINE = re.compile(r"^([0-9A-Fa-f]{2})[:-]?([0-9A-Fa-f]{2})[:-]?([0-9A-Fa-f]{2})(\S*)\s+(.*)$")


def prefix(mac):
    """The first three bytes as six upper-case hex digits, or ""."""
    digits = re.sub(r"[^0-9A-Fa-f]", "", mac or "")
    return digits[:6].upper() if len(digits) >= 6 else ""


def is_random(mac):
    """A locally administered address: phones and tags make these up to hide who they are."""
    p = prefix(mac)
    return bool(p) and bool(int(p[1], 16) & 0x2)


def _clean(name):
    name = " ".join(name.split()).strip(" ,.")
    for tail in (" Co., Ltd", " Co.,Ltd", " Co. Ltd", " Corporation", " Corp", " Inc", ", Inc", " Ltd", " LLC",
                 " GmbH", " Limited", " Technologies", " Technology"):
        if name.lower().endswith(tail.lower()) and len(name) > len(tail) + 2:
            name = name[:-len(tail)].rstrip(" ,.")
    return name


def parse(path):
    """{"AABBCC": "Vendor"} from any of the common list formats."""
    table = {}
    path = Path(path)
    with open(path, encoding="utf-8", errors="replace") as f:
        if path.suffix == ".csv":
            for row in csv.reader(f):
                if len(row) >= 3 and _HEX.match(row[1].strip()):
                    table[row[1].strip().upper()] = _clean(row[2])
            return table
        for line in f:
            m = _LINE.match(line.rstrip("\n"))
            if not m or m.group(4):                  # skip comments and longer, partial-byte blocks (MA-M, MA-S)
                continue
            rest = re.sub(r"^\((hex|base 16)\)", "", m.group(5).strip()).strip()
            name = rest.split("\t")[-1].strip()      # Wireshark manuf: short name, tab, full name
            if name:
                table[(m.group(1) + m.group(2) + m.group(3)).upper()] = _clean(name)
    return table


class Vendors:
    """Finds a list on first use. Lookups are cheap."""

    def __init__(self, paths=None):
        self.paths = [Path(p) for p in (paths if paths is not None else (str(SAVED),) + SYSTEM_LISTS)]
        self._table = None
        self.source = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._table is not None:
                return self._table
            self._table = {}
            for path in self.paths:
                try:
                    if path.is_file():
                        table = parse(path)
                        if len(table) > 100:
                            self._table, self.source = table, path
                            break
                except (OSError, UnicodeError, csv.Error):
                    continue
            return self._table

    @property
    def available(self):
        return bool(self._load())

    def name(self, mac, mfgr=None):
        if isinstance(mfgr, int) and mfgr in BT_COMPANIES:
            return BT_COMPANIES[mfgr]
        if is_random(mac):
            return RANDOM
        return self._load().get(prefix(mac)) or UNKNOWN

    def reload(self):
        with self._lock:
            self._table = None
            self.source = None

    def download(self, url=IEEE_URL, target=SAVED, timeout=60):
        """Save the IEEE list for next time. Raises OSError when the network says no."""
        request = urllib.request.Request(url, headers={"User-Agent": "QuartermasterDesktop"})
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            data = reply.read()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".part")
        tmp.write_bytes(data)
        if len(parse(tmp)) < 100:
            tmp.unlink()
            raise OSError("The vendor list that came back was empty")
        os.replace(tmp, target)
        self.reload()
        return target


VENDORS = Vendors()
