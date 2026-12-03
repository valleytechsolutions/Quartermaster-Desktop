"""Report access points from the Windows Native Wi-Fi API."""

from contextlib import contextmanager
import ctypes as c
import threading
import time
import uuid

from .wifi import ScanUnavailable, band_of, capabilities, channel_of, security_label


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
                adapters.append({"interface": ident, "label": label or "Wi-Fi", "bands": [], "external": False,
                                 "monitor": False, "driver": "Windows WLAN", "usb_id": "", "windows": True})
        return adapters

    def scan(self, interface):
        guid = GUID.from_buffer_copy(uuid.UUID(interface).bytes_le)
        ready = threading.Event()
        failed = False

        @self.callback_type
        def notification(data, _):
            nonlocal failed
            event = data.contents
            if event.source == ACM and event.code in (SCAN_COMPLETE, SCAN_FAILED) and bytes(event.guid) == bytes(guid):
                failed = event.code == SCAN_FAILED
                ready.set()

        with self.handle() as handle:
            check(self.api.WlanRegisterNotification(handle, ACM, False, notification, None, None, None))
            started = time.time_ns() // 100 + FILETIME_EPOCH
            check(self.api.WlanScan(handle, c.byref(guid), None, None, None))
            ready.wait(4)
            if failed:
                raise ScanUnavailable("Windows Wi-Fi scan failed. Retrying.")
            with self.buffer(self.api.WlanGetNetworkBssList, handle, c.byref(guid), None, 3, False, None) as base:
                size, count = (DWORD * 2).from_address(base)
                end = 8 + count * c.sizeof(Bss)
                if end > size:
                    raise ScanUnavailable("Windows Wi-Fi returned an incomplete scan")
                found = []
                for offset in range(8, end, c.sizeof(Bss)):
                    entry = Bss.from_address(base + offset)
                    if entry.host_timestamp and entry.host_timestamp < started:
                        continue
                    ie = offset + entry.ie_offset
                    data = c.string_at(base + ie, entry.ie_size) if end <= ie <= size - entry.ie_size else b""
                    found.append(record(entry, data))
                return found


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
    def __init__(self, adapter):
        self.adapter, self.interface = adapter, adapter["interface"]
        self.method = "Windows WLAN"
        self.last_error = ""
        self.sweeps, self.last_sweep_seconds = 0, 0.0

    def scan(self):
        started = time.monotonic()
        networks = Wlan().scan(self.interface)
        self.sweeps += 1
        self.last_sweep_seconds = time.monotonic() - started
        return networks
