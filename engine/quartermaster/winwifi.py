"""Report access points from the Windows Native Wi-Fi API."""

from contextlib import contextmanager
import ctypes as c
import re
import subprocess
import threading
import time
import uuid

from .wifi import ScanUnavailable, band_of, capabilities, channel_of, security_label


NETWORK_KEY = r"SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\{%s}\Connection"
BAND_LINE = re.compile(r"^\s*(2\.4|5|6) GHz \[", re.M)
USB_ID = re.compile(r"^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.I)
_bands = {}     # (interface, device) -> bands its driver supports; these stay the same while it is plugged in

DWORD = c.c_uint32
PTR = c.c_void_p
GUID = c.c_ubyte * 16
ACM, SCAN_COMPLETE, SCAN_FAILED = 8, 7, 8
FILETIME_EPOCH = 116444736000000000


class Interface(c.Structure):
    _fields_ = [("guid", GUID), ("description", c.c_uint16 * 256), ("state", DWORD)]


class Bss(c.Structure):
    _fields_ = [("ssid_length", DWORD), ("ssid", c.c_ubyte * 32), ("phy", DWORD), ("mac", c.c_ubyte * 6),
                ("bss_type", DWORD), ("phy_type", DWORD), ("rssi", c.c_int32), ("quality", DWORD),
                ("in_domain", c.c_ubyte), ("beacon_period", c.c_uint16), ("timestamp", c.c_uint64),
                ("host_timestamp", c.c_uint64), ("flags", c.c_uint16), ("frequency_khz", DWORD),
                ("rate_count", DWORD), ("rates", c.c_uint16 * 126), ("ie_offset", DWORD), ("ie_size", DWORD)]


class Notification(c.Structure):
    _fields_ = [("source", DWORD), ("code", DWORD), ("guid", GUID), ("data_size", DWORD), ("data", PTR)]


def connection(ident):
    """(connection name, device instance) Windows keeps for a network interface, or two empty strings."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, NETWORK_KEY % ident.upper()) as key:
            return tuple(str(winreg.QueryValueEx(key, name)[0]) for name in ("Name", "PnPInstanceID"))
    except OSError:
        return "", ""


def driver_bands(name, runner=subprocess.run):
    """The bands an adapter's driver supports. The WLAN API has no documented query for them; netsh lists them."""
    if not name:
        return []
    try:
        result = runner(["netsh", "wlan", "show", "drivers", "interface=" + name], capture_output=True, text=True,
                        errors="replace", timeout=5, check=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    heard = set(BAND_LINE.findall(result.stdout or ""))
    return [band for band in ("2.4", "5", "6") if band in heard]


def describe(ident, label, connection=connection, bands=driver_bands):
    """What the scanner and the pages need to know about one adapter."""
    name, device = connection(ident)
    usb = USB_ID.match(device)
    key = (ident, device)
    if key not in _bands:
        found = bands(name)
        if found:
            if len(_bands) >= 16:
                _bands.clear()
            _bands[key] = found
    return {"interface": ident, "label": label or "Wi-Fi", "bands": list(_bands.get(key, ())),
            "external": usb is not None, "monitor": False, "driver": "Windows WLAN",
            "usb_id": ("%s:%s" % usb.groups()).lower() if usb else "", "windows": True}


def without_interface(adapters, rows=None):
    """USB Wi-Fi adapters that are plugged in but give Windows no Wi-Fi interface, usually for want of a driver."""
    from . import hardware
    if rows is None:
        from .winsdr import usb_rows
        rows = usb_rows()
    working = {a["usb_id"] for a in adapters if a.get("usb_id")}
    found = {}
    for row in rows:
        match = USB_ID.match(str(row.get("instance", "")))
        usb_id = ("%s:%s" % match.groups()).lower() if match else ""
        chip = hardware.USB_CHIPS.get(usb_id, "")
        # A combined adapter also shows its Bluetooth half, which has a driver and problems of its own.
        if usb_id in working or not (chip or usb_id in hardware.USB_ADAPTERS) or \
                not row.get("problem") or row.get("kind") == "Bluetooth":
            continue
        # One entry for each adapter: the parts of a combined device share its parent.
        port = row["parent"] if USB_ID.match(str(row.get("parent", ""))) else row["instance"]
        found[port] = {"usb_id": usb_id, "port": port, "chip": chip, "disc": False, "plugged": "", "bound": [],
                       "label": hardware.USB_ADAPTERS.get(usb_id) or hardware.CHIPS[chip][0] + " adapter",
                       "why": hardware.WINDOWS_DRIVER if row["problem"] in (1, 18, 28) else hardware.STALLED}
    return [found[port] for port in sorted(found)]


class Turns:
    """Keeps adapters that sweep on their own from starting together.

    Windows chooses the channels of a sweep, so two adapters that start at the same moment are likely to visit the
    same channels at the same time. Spreading their starts gives each channel a visit from the second adapter while
    the first is elsewhere. An adapter waits a fraction of a sweep at most, and one alone never waits."""

    FIRST, SHARE = 1.0, 0.5

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.starts, self.lengths = {}, {}

    def wait(self, name, present, length=0.0):
        """Seconds until `name` may start its next sweep. `present` is every adapter scanning now."""
        with self.lock:
            for known in (self.starts, self.lengths):
                for gone in [n for n in known if n not in present]:
                    del known[gone]
            if length > 0:
                # A sweep that ran past the wait for it ends the next one early: the longer of two is its length.
                self.lengths[name] = (self.lengths.get(name, (0, 0))[1], length)
            now = self.clock()
            if len(present) < 2:
                self.starts[name] = now
                return 0.0
            lengths = [max(pair) for pair in self.lengths.values()]
            gap = min(lengths) * self.SHARE / len(present) if lengths else self.FIRST
            start = now
            for other in sorted(at for n, at in self.starts.items() if n != name):
                if abs(start - other) < gap:
                    start = other + gap
            self.starts[name] = start
            return start - now


def check(code):
    if code == 5:
        raise ScanUnavailable("Allow desktop location access in Windows Settings to scan Wi-Fi")
    if code == 1062:
        raise ScanUnavailable("Start the Windows WLAN AutoConfig service to scan Wi-Fi")
    if code:
        raise ScanUnavailable("Windows Wi-Fi error %d" % code)


class Wlan:
    def __init__(self):
        self.api = c.WinDLL("wlanapi.dll")
        self.callback_type = c.WINFUNCTYPE(None, c.POINTER(Notification), PTR)
        for name, args in (
            ("WlanOpenHandle", (DWORD, PTR, PTR, PTR)), ("WlanCloseHandle", (PTR, PTR)),
            ("WlanEnumInterfaces", (PTR, PTR, PTR)), ("WlanScan", (PTR, PTR, PTR, PTR, PTR)),
            ("WlanRegisterNotification", (PTR, DWORD, c.c_int, self.callback_type, PTR, PTR, PTR)),
            ("WlanGetNetworkBssList", (PTR, PTR, PTR, DWORD, c.c_int, PTR, PTR)),
        ):
            fn = getattr(self.api, name)
            fn.argtypes, fn.restype = args, DWORD
        self.api.WlanFreeMemory.argtypes = (PTR,)
        self.api.WlanFreeMemory.restype = None

    @contextmanager
    def handle(self):
        handle, version = PTR(), DWORD()
        check(self.api.WlanOpenHandle(2, None, c.byref(version), c.byref(handle)))
        try:
            yield handle
        finally:
            self.api.WlanCloseHandle(handle, None)

    @contextmanager
    def buffer(self, fn, *args):
        pointer = PTR()
        check(fn(*args, c.byref(pointer)))
        try:
            yield pointer.value
        finally:
            self.api.WlanFreeMemory(pointer)

    def adapters(self):
        adapters = []
        with self.handle() as handle, self.buffer(self.api.WlanEnumInterfaces, handle, None) as base:
            count = DWORD.from_address(base).value
            for index in range(count):
                item = Interface.from_address(base + 8 + index * c.sizeof(Interface))
                if item.state == 0:
                    continue  # WLAN_INTERFACE_STATE not ready
                name = c.string_at(c.addressof(item) + Interface.description.offset, 512)
                label = name.decode("utf-16-le", errors="replace").split("\0", 1)[0]
                ident = str(uuid.UUID(bytes_le=bytes(item.guid)))
                adapters.append(describe(ident, label))
        # USB first and widest first, the order every other platform uses.
        return sorted(adapters, key=lambda a: (not a["external"], -len(a["bands"]), a["interface"]))

    def watch(self, interface):
        return Watch(self, interface)


class Watch:
    """One adapter's scans on one open handle: start one, hear when it is over, read what was received so far."""

    def __init__(self, wlan, interface):
        self.wlan, self.api = wlan, wlan.api
        self.guid = GUID.from_buffer_copy(uuid.UUID(interface).bytes_le)
        self.over, self.failed = threading.Event(), False
        self.handle, version = PTR(), DWORD()
        self._callback = wlan.callback_type(self._notified)       # kept: Windows calls it for as long as the handle is open
        check(self.api.WlanOpenHandle(2, None, c.byref(version), c.byref(self.handle)))
        try:
            check(self.api.WlanRegisterNotification(self.handle, ACM, False, self._callback, None, None, None))
        except BaseException:
            self.close()
            raise

    def _notified(self, data, _):
        event = data.contents
        if event.source == ACM and event.code in (SCAN_COMPLETE, SCAN_FAILED) and \
                bytes(event.guid) == bytes(self.guid):
            self.failed = event.code == SCAN_FAILED
            self.over.set()

    def start(self):
        self.failed = False
        self.over.clear()
        check(self.api.WlanScan(self.handle, c.byref(self.guid), None, None, None))

    def read(self, since):
        """Networks received since a FILETIME, each with how many seconds ago. The list also holds older ones."""
        now = filetime()
        with self.wlan.buffer(self.api.WlanGetNetworkBssList, self.handle, c.byref(self.guid), None, 3, False,
                              None) as base:
            size, count = (DWORD * 2).from_address(base)
            end = 8 + count * c.sizeof(Bss)
            if end > size:
                raise ScanUnavailable("Windows Wi-Fi returned an incomplete scan")
            found = []
            for offset in range(8, end, c.sizeof(Bss)):
                entry = Bss.from_address(base + offset)
                if entry.host_timestamp and entry.host_timestamp < since:
                    continue
                ie = offset + entry.ie_offset
                data = c.string_at(base + ie, entry.ie_size) if end <= ie <= size - entry.ie_size else b""
                network = record(entry, data)
                age = (now - entry.host_timestamp) / 1e7
                if entry.host_timestamp and 0 <= age < 60:
                    network["lag"] = age
                found.append((entry.host_timestamp, network))
            return found

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self.api.WlanCloseHandle(handle, None)


def filetime():
    return time.time_ns() // 100 + FILETIME_EPOCH


CIPHERS = {2: "TKIP", 4: "CCMP", 8: "GCMP", 9: "GCMP-256", 10: "CCMP-256"}
AUTH = {1: "EAP", 2: "PSK", 3: "EAP", 4: "PSK", 5: "EAP", 6: "PSK", 8: "SAE", 9: "SAE",
        11: "EAP", 12: "EAP", 13: "EAP", 14: "EAP", 15: "EAP", 16: "SAE", 17: "SAE", 18: "OWE"}


def security(data, oui):
    """Decode the pairwise cipher and authentication suites of an RSN or WPA element."""
    if len(data) < 10 or data[:2] != b"\x01\x00":
        return None
    pairs = int.from_bytes(data[6:8], "little")
    offset = 8 + 4 * pairs
    if offset + 2 > len(data):
        return None
    count = int.from_bytes(data[offset:offset + 2], "little")
    if offset + 2 + 4 * count > len(data):
        return None
    ciphers = [CIPHERS[i] for prefix, i in suites(data[8:offset]) if prefix == oui and i in CIPHERS]
    auth = [AUTH.get(i, "AKM-%d" % i) for prefix, i in suites(data[offset + 2:offset + 2 + 4 * count])
            if prefix == oui]
    return {"pairwise": ciphers, "auth": auth or ["UNKNOWN"]}


def suites(data):
    return ((data[i:i + 3], data[i + 3]) for i in range(0, len(data), 4))


def record(entry, data):
    ssid = bytes(entry.ssid[:min(entry.ssid_length, 32)]).decode("utf-8", "replace").strip("\0")
    freq = entry.frequency_khz // 1000 or None
    network = {"bssid": bytes(entry.mac).hex(":").upper(), "ssid": ssid, "rssi": entry.rssi, "hidden": not ssid,
               "frequency": freq, "channel": channel_of(freq), "band": band_of(freq), "last_seen_ms": None,
               "privacy": bool(entry.flags & 16), "ibss": bool(entry.flags & 2), "wpa": None, "rsn": None,
               "wps": False}
    pos = 0
    while pos + 2 <= len(data):
        kind, length = data[pos:pos + 2]
        end = pos + 2 + length
        if end > len(data):
            break
        value = data[pos + 2:end]
        if kind == 48:
            network["rsn"] = security(value, b"\x00\x0f\xac")
        if kind == 221:
            if value.startswith(b"\x00\x50\xf2\x01"):
                network["wpa"] = security(value[4:], b"\x00\x50\xf2")
            elif value.startswith(b"\x00\x50\xf2\x04"):
                network["wps"] = True
        pos = end
    network["capabilities"] = capabilities(network)
    network["security"] = security_label(network)
    return network


class WindowsScanner:
    """One adapter. scan() returns what came in during the last LOOK seconds at most, while the sweep goes on.

    A sweep of three bands can take longer than the four seconds older Windows promised. It is never cut short by
    asking for the next one: 6 GHz comes last, and would not be reached. The next one starts the moment it ends."""

    LOOK, LONGEST = 1.0, 20.0

    def __init__(self, adapter, watch=None, clock=time.monotonic):
        self.adapter, self.interface = adapter, adapter["interface"]
        self.method = "Windows WLAN"
        self.last_error = ""
        self.sweeps, self.last_sweep_seconds = 0, 0.0
        self.clock = clock
        self._make = watch or (lambda interface: Wlan().watch(interface))
        self._watch, self._began, self._since, self._heard = None, None, None, {}

    @property
    def sweeping(self):
        return self._began is not None

    def scan(self):
        try:
            return self._scan()
        except BaseException:
            self.close()
            raise

    def _scan(self):
        if self._watch is None:
            self._watch = self._make(self.interface)
        if self._began is None:
            self._since = self._since or filetime()
            self._watch.start()
            self._began = self.clock()
        over = self._watch.over.wait(self.LOOK)
        now = self.clock()
        if over and self._watch.failed:
            raise ScanUnavailable("Windows Wi-Fi scan failed. Retrying.")
        read_at = filetime()
        rows = self._watch.read(self._since)
        if over or now - self._began > self.LONGEST:
            self.last_sweep_seconds = now - self._began
            self._began = None
            self.sweeps += 1
        # Looked at again a second later, a network counts again only when it was received again.
        networks, heard = [], {}
        for stamp, network in rows:
            key = network["bssid"], network["frequency"]
            heard[key] = stamp
            if stamp and self._heard.get(key) == stamp or not stamp and self._began is not None:
                continue
            networks.append(network)
        self._heard = heard
        self._since = read_at - 20000000          # two seconds over: what came in while the list was being read
        return networks

    def close(self):
        watch, self._watch, self._began = self._watch, None, None
        if watch is not None:
            watch.close()
