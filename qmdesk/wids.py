"""Wireless intrusion checks on the networks every scan already hears, in the spirit of the alerts Kismet raises.

Kismet (GPL) is used for ideas only: nothing here is taken from its code. Every check runs on the network records
the engine's scans give, managed scans and Deep scan alike, so none of them needs monitor mode, and none of them
sends anything. Each one is a pattern rather than a device, so it reaches Drive Alerts as an incident: one alert,
with its evidence, and then quiet for a while.

- Security dropped: an access point that was protected now offers the same network open, with WEP or with old
  WPA. Either its owner turned the protection off, or something is answering with its address.
- Spoofed network: one of your own networks, by name, from an address that is not one of yours.
- Karma AP: one access point answering to many different network names in a short time, as Karma and MANA style
  rogue access points do to catch phones that call out for networks they know.
- Malformed name: a network name with control characters, format strings or script, which are meant to break or
  take over the devices and dashboards that show it.

No Qt in here, so every check is tested on its own.
"""

from collections import OrderedDict, deque
import re
import subprocess

# How strong each security label of the engine is. Only a drop from STRONG_FROM to WEAK_TO or below alerts: a
# network moving between WPA2 and WPA3 is a normal change of settings.
STRENGTH = {"OPEN": 0, "WEP": 1, "WPA": 2, "OWE": 3, "WPA2": 3, "WPA2/3": 4, "EAP": 4, "WPA3": 5}
STRONG_FROM, WEAK_TO = 3, 2
DROP_HITS = 2              # sweeps each way before a drop counts, so one odd scan never alerts
DROP_KEEP = 1800.0         # seconds an access point's earlier security is remembered
SPOOF_HITS, SPOOF_WINDOW = 2, 120.0
KARMA_NAMES, KARMA_WINDOW = 4, 600.0
NEAR_LAST_OCTET = 16       # the radios of one router: the same address but for the last octet, this close
LIMIT = 4096               # access points remembered at once

FORMAT = re.compile(r"%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?(?:hh|h|ll|l|z)?[nspx]")
SCRIPT = re.compile(r"<\s*/?\s*(?:script|img|svg|iframe)\b|javascript:|\$\(|`[^`]*`|\$\{", re.I)


def strength(security):
    return STRENGTH.get(str(security or "").upper())


def _mac(value):
    text = str(value or "").strip().upper().replace("-", ":")
    return text if re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", text) else None


def _prefix(value):
    text = str(value or "").strip().upper().replace("-", ":").rstrip(":")
    return text if re.fullmatch(r"(?:[0-9A-F]{2}:){2,4}[0-9A-F]{2}", text) else None


def parse_my_network(entry):
    """One "My networks" entry: "Name = AA:BB:CC:DD:EE:F0, AA:BB:CC:DD" as (name, addresses, prefixes), or None.

    Addresses are full ones; prefixes are the start of an address (three to five octets) that covers a mesh of
    access points of one maker. An entry without any address cannot tell your access points from others, so it
    is left out."""
    name, sep, rest = str(entry or "").rpartition("=")
    if not sep:
        return None
    name = name.strip()
    if not name or len(name) > 32:
        return None
    addresses, prefixes = set(), set()
    for part in re.split(r"[,\s]+", rest.strip()):
        if not part:
            continue
        full = _mac(part)
        if full:
            addresses.add(full)
            continue
        start = _prefix(part)
        if start:
            prefixes.add(start)
            continue
        return None
    if not addresses and not prefixes:
        return None
    return name, frozenset(addresses), frozenset(prefixes)


def my_network_entry(name, addresses):
    """The entry for a network and its addresses, as parse_my_network reads it."""
    return "%s = %s" % (str(name).strip()[:32], ", ".join(sorted({a.upper() for a in addresses if _mac(a)})))


def _same_router(one, other):
    """Two radios of one router: the same address but for the last octet, close together, and the
    locally administered bit, which routers flip for their guest networks."""
    try:
        a, b = one.split(":"), other.split(":")
        first_a, first_b = int(a[0], 16) & ~0x02, int(b[0], 16) & ~0x02
        return first_a == first_b and a[1:5] == b[1:5] and abs(int(a[5], 16) - int(b[5], 16)) <= NEAR_LAST_OCTET
    except (ValueError, IndexError, AttributeError):
        return False


def is_mine(bssid, addresses, prefixes):
    if bssid in addresses or any(bssid.startswith(p) for p in prefixes):
        return True
    return any(_same_router(bssid, known) for known in addresses)


def bad_name(ssid):
    """Why a network name looks made to attack whatever shows it, or ""."""
    text = str(ssid or "").replace("\x00", "")
    if not text:
        return ""
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in text):
        return "control characters in the name"
    found = FORMAT.findall(text)
    # One "%s" can be a typo; "%n", which writes memory, or two conversions are made to attack.
    if any(f.endswith("n") for f in found) or len(found) >= 2:
        return "format string in the name (%s)" % "".join(found[:4])
    if SCRIPT.search(text):
        return "script or shell code in the name"
    return ""


def shown_name(ssid):
    """A name that is safe to show and log: control characters as \\xNN."""
    return "".join(c if 0x20 <= ord(c) != 0x7f else "\\x%02x" % ord(c) for c in str(ssid or ""))[:64]


class Finding:
    """One pattern found: what Drive Alerts needs to raise it."""

    __slots__ = ("kind", "tag", "evidence", "name", "rssi", "address")

    def __init__(self, kind, tag, evidence, name, rssi, address):
        self.kind, self.tag, self.evidence, self.name, self.rssi, self.address = (kind, tag, evidence, name, rssi,
                                                                                   address)

    def __repr__(self):
        return "Finding(%s, %s, %r)" % (self.kind, self.address, self.evidence)


class NetworkChecks:
    """Every check, fed one sweep at a time. Not thread safe: Drive Alerts feeds it from its one worker thread."""

    def __init__(self, my_networks=()):
        self.aps = OrderedDict()          # bssid -> {"ssid", "strong", "weak", "names"}
        self._spoofers = OrderedDict()
        self._named = set()
        self._plain = set()         # names already judged harmless: nearly every name, every sweep
        self.set_networks(my_networks)

    def set_networks(self, entries):
        mine = {}
        for entry in entries or ():
            parsed = parse_my_network(entry)
            if parsed is None:
                continue
            name, addresses, prefixes = parsed
            known = mine.get(name, (frozenset(), frozenset()))
            mine[name] = (known[0] | addresses, known[1] | prefixes)
        self.mine = mine

    def observe(self, networks, now):
        found = []
        for net in networks:
            bssid = _mac(net.get("bssid"))
            if bssid is None:
                continue
            ssid = net.get("ssid") or ""
            rssi = net.get("rssi")
            ap = self.aps.get(bssid)
            if ap is None:
                ap = self.aps[bssid] = {"strong": None, "weak": None, "names": deque(maxlen=32)}
                while len(self.aps) > LIMIT:
                    self.aps.popitem(last=False)
            else:
                self.aps.move_to_end(bssid)
            if ssid:
                drop = self._drop(ap, bssid, ssid, net, now)
                if drop:
                    found.append(drop)
                karma = self._karma(ap, bssid, ssid, rssi, now)
                if karma:
                    found.append(karma)
                spoof = self._spoof(bssid, ssid, rssi, now)
                if spoof:
                    found.append(spoof)
            if ssid in self._plain:
                continue
            why = bad_name(ssid)
            if not why:
                if len(self._plain) > 8192:
                    self._plain.clear()
                self._plain.add(ssid)
            elif (bssid, ssid) not in self._named:
                if len(self._named) > 4096:
                    self._named.clear()
                self._named.add((bssid, ssid))
                found.append(Finding("badname", bssid, "%s: \"%s\"" % (why[0].upper() + why[1:], shown_name(ssid)),
                                     shown_name(ssid), rssi, bssid))
        return found

    def _drop(self, ap, bssid, ssid, net, now):
        level = strength(net.get("security"))
        if level is None:
            return None
        side = "strong" if level >= STRONG_FROM else "weak" if level <= WEAK_TO else None
        if side is None:
            return None
        other = "weak" if side == "strong" else "strong"
        held = ap[side]
        if held is None or held["ssid"] != ssid or now - held["last"] > DROP_KEEP:
            held = ap[side] = {"ssid": ssid, "label": net.get("security"), "hits": 0, "first": now, "last": now,
                               "rssi": net.get("rssi")}
        held["hits"] += 1
        held["last"] = now
        held["label"] = net.get("security")
        held["rssi"] = net.get("rssi")
        peer = ap[other]
        if peer is None or peer["ssid"] != ssid or now - peer["last"] > DROP_KEEP:
            return None
        strong, weak = (held, peer) if side == "strong" else (peer, held)
        if strong["hits"] < DROP_HITS or weak["hits"] < DROP_HITS:
            return None
        if strong["first"] < weak["first"]:
            both = strong["last"] > weak["first"]       # still protected after it was first heard weak
        else:
            both = weak["last"] > strong["first"]       # weak first: only a copy if it stays weak as well
            if not both:
                return None                             # it got stronger: an upgrade, not a drop
        if both:
            how = "is heard %s and %s by turns, as a copy of it would be" % (strong["label"], weak["label"])
        else:
            how = "was %s and is now %s" % (strong["label"], weak["label"])
        evidence = "%s (%s) %s" % (shown_name(ssid), bssid, how)
        if weak["label"] in ("OPEN", "WEP"):
            evidence += "; anyone nearby can join it" if weak["label"] == "OPEN" else "; WEP is broken in minutes"
        return Finding("cryptodrop", bssid, evidence, shown_name(ssid), weak["rssi"], bssid)

    def _karma(self, ap, bssid, ssid, rssi, now):
        names = ap["names"]
        if not names or names[-1][1] != ssid:
            names.append((now, ssid))
        while names and now - names[0][0] > KARMA_WINDOW:
            names.popleft()
        distinct = list(dict.fromkeys(name for _, name in names))
        if len(distinct) < KARMA_NAMES:
            return None
        evidence = "One access point answered to %d names in %d min: %s" % (
            len(distinct), KARMA_WINDOW // 60, ", ".join(shown_name(n) for n in distinct[:6]) +
            (", ..." if len(distinct) > 6 else ""))
        return Finding("karma", bssid, evidence, "%d names on %s" % (len(distinct), bssid), rssi, bssid)

    def _spoof(self, bssid, ssid, rssi, now):
        mine = self.mine.get(ssid)
        if mine is None or is_mine(bssid, *mine):
            return None
        times = self._spoofers.setdefault((ssid, bssid), deque(maxlen=8))
        self._spoofers.move_to_end((ssid, bssid))
        times.append(now)
        while times and now - times[0] > SPOOF_WINDOW:
            times.popleft()
        while len(self._spoofers) > 512:
            self._spoofers.popitem(last=False)
        if len(times) < SPOOF_HITS:
            return None
        evidence = "Your network %s from %s, which is not one of your access points" % (shown_name(ssid), bssid)
        return Finding("spoof", (ssid, bssid), evidence, shown_name(ssid), rssi, bssid)


def parse_link(text):
    """(ssid, bssid) from `iw dev <if> link`, or None when it is not connected."""
    match = re.search(r"Connected to ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})", text or "")
    ssid = re.search(r"^\s*SSID: (.*)$", text or "", re.M)
    if not match or not ssid or not ssid.group(1).strip():
        return None
    return ssid.group(1).strip()[:32], match.group(1).upper()


def connected_networks(runner=subprocess.run):
    """The Wi-Fi networks this computer is connected to now, as [(ssid, bssid)]."""
    found = []
    try:
        listing = runner(["iw", "dev"], capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return found
    for name in re.findall(r"^\s*Interface (\S+)", listing or "", re.M):
        try:
            text = runner(["iw", "dev", name, "link"], capture_output=True, text=True, timeout=5,
                          check=False).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        link = parse_link(text)
        if link and link not in found:
            found.append(link)
    return found
