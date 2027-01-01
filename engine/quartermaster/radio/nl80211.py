"""The little of nl80211 a wardriver needs, spoken directly: no `iw` process for each scan.

Everything here except `trigger` and `set_country` works without privileges: scan results, scan events and the list of
channels are readable by any user. The radio helper runs the two that are not.
"""

import errno
import os
import socket
import struct
import time

NETLINK_GENERIC, SOL_NETLINK, ADD_MEMBERSHIP, RCVBUFFORCE = 16, 270, 1, 33
CTRL, GETFAMILY = 0x10, 3
REQUEST, ACK, DUMP = 1, 4, 0x300
ERROR, DONE = 2, 3

GET_WIPHY, GET_INTERFACE, SET_REG, GET_REG = 1, 5, 27, 31
GET_SCAN, TRIGGER, RESULTS, ABORTED, REG_CHANGE, WIPHY_REG_CHANGE, BEACON_HINT = 32, 33, 34, 35, 36, 113, 42
A_WIPHY, A_IFINDEX, A_IFTYPE, A_BANDS, A_ALPHA2, A_FREQS, A_SSIDS, A_BSS = 1, 3, 5, 22, 33, 44, 45, 47
A_USER_REG_HINT_TYPE, A_SCAN_FLAGS, A_SPLIT, A_SELF_MANAGED = 154, 158, 174, 216
FLAG_FLUSH = 2
B_BSSID, B_FREQ, B_TSF, B_CAPABILITY, B_IES, B_MBM, B_STATUS, B_SEEN_MS, B_BEACON_IES, B_BOOTTIME = (
    1, 2, 3, 5, 6, 7, 9, 10, 11, 15)


class Busy(OSError):
    """The radio is already scanning for somebody else, usually NetworkManager."""


def attr(kind, payload=b""):
    size = 4 + len(payload)
    return struct.pack("HH", size, kind) + payload + b"\0" * (-size % 4)


def u32(value):
    return struct.pack("I", value)


def attributes(data, at=0, end=None):
    """(kind, start, end) of each attribute. Offsets, so that a large dump is not copied over and over."""
    end = len(data) if end is None else end
    while at + 4 <= end:
        size, kind = struct.unpack_from("HH", data, at)
        if size < 4 or at + size > end:
            return
        yield kind & 0x3FFF, at + 4, at + size
        at += (size + 3) & ~3


def messages(data):
    at = 0
    while at + 16 <= len(data):
        size, kind, flags, seq, _ = struct.unpack_from("IHHII", data, at)
        if size < 16 or at + size > len(data):
            return
        yield kind, seq, at + 16, at + size
        at += (size + 3) & ~3


class Netlink:
    """One generic netlink socket. Use one for requests and another for events."""

    def __init__(self, groups=(), timeout=3.0):
        self.sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW | socket.SOCK_CLOEXEC, NETLINK_GENERIC)
        self.seq = 0
        try:
            self.sock.bind((0, 0))
            self.sock.settimeout(timeout)
            try:
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            except OSError:
                pass
            self.family, known = self._family()
            for group in groups:
                if group in known:
                    self.sock.setsockopt(SOL_NETLINK, ADD_MEMBERSHIP, known[group])
        except BaseException:
            self.sock.close()
            raise

    def close(self):
        self.sock.close()

    def fileno(self):
        return self.sock.fileno()

    def _send(self, family, command, attrs, flags):
        self.seq += 1
        body = struct.pack("BBH", command, 1, 0) + b"".join(attrs)
        self.sock.send(struct.pack("IHHII", 16 + len(body), family, flags, self.seq, 0) + body)
        return self.seq

    def _family(self):
        seq = self._send(CTRL, GETFAMILY, [attr(2, b"nl80211\0")], REQUEST)
        number, groups = None, {}
        while number is None:
            data = self.sock.recv(1 << 16)
            for kind, got, start, end in messages(data):
                if got != seq:
                    continue
                if kind == ERROR:
                    raise OSError(-struct.unpack_from("i", data, start)[0] or errno.ENOENT, "No Wi-Fi support in Linux")
                for name, a, b in attributes(data, start + 4, end):
                    if name == 1:
                        number = struct.unpack_from("H", data, a)[0]
                    elif name == 7:
                        for _, x, y in attributes(data, a, b):
                            entry = {k: data[p:q] for k, p, q in attributes(data, x, y)}
                            if 1 in entry and 2 in entry:
                                groups[entry[1].rstrip(b"\0").decode()] = struct.unpack("I", entry[2])[0]
        return number, groups

    def request(self, command, *attrs):
        """Send a command and wait for the kernel's answer. Raises OSError with its error number."""
        seq = self._send(self.family, command, attrs, REQUEST | ACK)
        while True:
            data = self.sock.recv(1 << 16)
            for kind, got, start, _ in messages(data):
                if got == seq and kind == ERROR:
                    code = -struct.unpack_from("i", data, start)[0]
                    if code == errno.EBUSY:
                        raise Busy(code, os.strerror(code))
                    if code:
                        raise OSError(code, os.strerror(code))
                    return

    def dump(self, command, *attrs):
        """(buffer, start, end) of each answer's attributes."""
        seq = self._send(self.family, command, attrs, REQUEST | DUMP)
        while True:
            data = self.sock.recv(1 << 18)
            for kind, got, start, end in messages(data):
                if got != seq:
                    continue
                if kind == DONE:
                    return
                if kind == ERROR:
                    code = -struct.unpack_from("i", data, start)[0]
                    if code:
                        raise OSError(code, os.strerror(code))
                    return
                if kind == self.family:
                    yield data, start + 4, end

    def events(self, seconds):
        """(command, ifindex) of what the kernel announces within `seconds`; returns after the first batch."""
        self.sock.settimeout(max(0.001, seconds))
        try:
            data, _, flags, _ = self.sock.recvmsg(1 << 16)
        except (TimeoutError, BlockingIOError):
            return []
        except OSError as exc:
            if exc.errno == errno.ENOBUFS:
                return [(None, None)]        # Events were lost: the caller must look for itself.
            raise
        if flags & socket.MSG_TRUNC:
            return [(None, None)]
        found = []
        for kind, _, start, end in messages(data):
            if kind != self.family:
                continue
            index = None
            for name, a, _ in attributes(data, start + 4, end):
                if name == A_IFINDEX:
                    index = struct.unpack_from("I", data, a)[0]
            found.append((data[start], index))
        return found


def trigger(link, ifindex, freqs, passive=False, flush=False):
    """Ask one radio to visit `freqs`. Needs CAP_NET_ADMIN. Raises Busy while another scan runs."""
    attrs = [attr(A_IFINDEX, u32(ifindex)), attr(A_FREQS, b"".join(attr(i, u32(f)) for i, f in enumerate(freqs)))]
    if not passive:
        attrs.append(attr(A_SSIDS, attr(0)))       # One empty name: ask every access point to answer.
    if flush:
        attrs.append(attr(A_SCAN_FLAGS, u32(FLAG_FLUSH)))
    link.request(TRIGGER, *attrs)


def set_country(link, code):
    """The user's own country as the regulatory hint. Needs CAP_NET_ADMIN. Linux may still limit it further."""
    link.request(SET_REG, attr(A_ALPHA2, code.encode("ascii") + b"\0"))


def country(link, wiphy=None):
    """The country Linux applies now, "00" for the world domain, "" when it cannot say."""
    try:
        for data, start, end in link.dump(GET_REG):
            found, phy = "", None
            for name, a, b in attributes(data, start, end):
                if name == A_ALPHA2:
                    found = data[a:b].rstrip(b"\0").decode("ascii", "replace")
                elif name == A_WIPHY:
                    phy = struct.unpack_from("I", data, a)[0]
            if phy == wiphy or (wiphy is None and phy is None):
                return found
    except OSError:
        pass
    return ""


def channels(link, wiphy=None):
    """{wiphy: {MHz: {"passive": bool, "radar": bool, "off": bool}}}: what Linux lets each radio listen to now."""
    found = {}
    for data, start, end in link.dump(GET_WIPHY, attr(A_SPLIT), *([attr(A_WIPHY, u32(wiphy))] if wiphy is not None else [])):
        phy, bands = None, []
        for name, a, b in attributes(data, start, end):
            if name == A_WIPHY:
                phy = struct.unpack_from("I", data, a)[0]
            elif name == A_BANDS:
                bands.append((a, b))
        if phy is None or (wiphy is not None and phy != wiphy):
            continue
        radio = found.setdefault(phy, {})
        for a, b in bands:
            for _, c, d in attributes(data, a, b):
                for kind, e, f in attributes(data, c, d):
                    if kind != 1:
                        continue
                    for _, g, h in attributes(data, e, f):
                        entry = {k: p for k, p, _ in attributes(data, g, h)}
                        if 1 in entry:
                            radio[struct.unpack_from("I", data, entry[1])[0]] = {
                                "passive": 3 in entry or 5 in entry, "radar": 5 in entry, "off": 2 in entry}
    return found


CIPHERS = {1: "WEP-40", 2: "TKIP", 4: "CCMP", 5: "WEP-104", 8: "GCMP", 9: "GCMP-256", 10: "CCMP-256"}
SUITES = {1: "IEEE 802.1X", 2: "PSK", 3: "FT/IEEE 802.1X", 4: "FT/PSK", 5: "IEEE 802.1X/SHA-256", 6: "PSK/SHA-256",
          8: "SAE", 9: "FT/SAE", 11: "IEEE 802.1X/SUITE-B", 12: "IEEE 802.1X/SUITE-B-192", 13: "FT/IEEE 802.1X/SHA-384",
          14: "FILS/SHA-256", 15: "FILS/SHA-384", 18: "OWE", 19: "PSK", 20: "PSK", 24: "SAE", 25: "FT/SAE"}


def _suites(body, at, oui, names):
    """A counted list of suite selectors, and where it ends. Short or wrong lists read as far as they go."""
    found = []
    if at + 2 > len(body):
        return found, len(body)
    count = struct.unpack_from("<H", body, at)[0]
    at += 2
    for _ in range(min(count, 32)):
        if at + 4 > len(body):
            break
        vendor, kind = body[at:at + 3], body[at + 3]
        name = names.get(kind) if vendor == oui else None
        found.append(name or "%s:%d" % (vendor.hex("-").upper(), kind))
        at += 4
    return found, at


def _security(body, oui):
    body = body[2:]                  # version
    pairwise, at = _suites(body, 4, oui, CIPHERS)
    auth, _ = _suites(body, at, oui, SUITES)
    return {"pairwise": pairwise, "auth": auth}


def neighbours(body):
    """The 6 GHz access points a Reduced Neighbor Report names: (MHz, BSSID), the BSSID "" where it is left out."""
    found, at = set(), 0
    while at + 4 <= len(body):
        header, operating, channel = struct.unpack_from("<HBB", body, at)
        count, size = (header >> 4 & 15) + 1, header >> 8
        at += 4
        freq = 5935 if operating == 136 and channel == 2 else 5950 + 5 * channel
        if 131 <= operating <= 137 and 5935 <= freq <= 7115:
            for start in range(at, min(at + count * size, len(body)), size or 1):
                own = body[start + 1:start + 7] if size >= 7 else b""
                found.add((freq, own.hex(":").upper() if any(own) and not own[0] & 1 else ""))
            if not size:
                found.add((freq, ""))
        at += count * size
    return found


def elements(raw):
    """What WiGLE and the screens want from a frame's information elements."""
    net = {"ssid": "", "hidden": True, "wps": False, "wpa": None, "rsn": None}
    near, ds, at, end = set(), None, 0, len(raw)
    while at + 2 <= end:
        kind, size = raw[at], raw[at + 1]
        body = raw[at + 2:at + 2 + size]
        if len(body) < size:
            break
        at += 2 + size
        if kind == 0:
            name = body[:32]
            net["hidden"] = not name.strip(b"\0")
            net["ssid"] = "" if net["hidden"] else name.decode("utf-8", "replace")
        elif kind == 3 and size:
            ds = body[0]
        elif kind == 48:
            net["rsn"] = _security(body, b"\x00\x0f\xac")
        elif kind == 201:
            near |= neighbours(body)
        elif kind == 221 and body[:3] == b"\x00\x50\xf2" and size > 3:
            if body[3] == 1:
                net["wpa"] = _security(body[4:], b"\x00\x50\xf2")
            elif body[3] == 4:
                net["wps"] = True
    return net, near, ds


def _u(data, a, b):
    return int.from_bytes(data[a:b], "little")


def heard(link, ifindex, since, now=None):
    """Every network the radio heard since the boot time `since` (seconds), and the 6 GHz access points they name.

    The kernel keeps what it heard for half a minute and sends all of it. Old entries are skipped by their time
    before anything else is read, so a crowded street costs little."""
    networks, near = [], set()
    now = time.clock_gettime(time.CLOCK_BOOTTIME) if now is None else now
    for data, start, end in link.dump(GET_SCAN, attr(A_IFINDEX, u32(ifindex))):
        for name, a, b in attributes(data, start, end):
            if name != A_BSS:
                continue
            entry = {k: (p, q) for k, p, q in attributes(data, a, b)}
            if B_BSSID not in entry or B_FREQ not in entry or B_MBM not in entry:
                continue
            if B_BOOTTIME in entry:
                at = _u(data, *entry[B_BOOTTIME]) / 1e9
            elif B_SEEN_MS in entry:
                at = now - _u(data, *entry[B_SEEN_MS]) / 1e3
            else:
                at = now
            if at < since:
                continue
            frequency = _u(data, *entry[B_FREQ])
            capability = _u(data, *entry[B_CAPABILITY]) if B_CAPABILITY in entry else 0
            net, named, ds = elements(data[slice(*entry[B_IES])] if B_IES in entry else b"")
            if B_BEACON_IES in entry and entry[B_BEACON_IES] != entry.get(B_IES):
                named |= elements(data[slice(*entry[B_BEACON_IES])])[1]
            near |= named
            net.update(bssid=data[slice(*entry[B_BSSID])].hex(":").upper(), frequency=frequency, ds=ds, near=named,
                       rssi=struct.unpack_from("i", data, entry[B_MBM][0])[0] / 100.0,
                       privacy=bool(capability & 16), ibss=bool(capability & 2), heard_at=at,
                       last_seen_ms=max(0, int((now - at) * 1000)))
            networks.append(net)
    return networks, near
