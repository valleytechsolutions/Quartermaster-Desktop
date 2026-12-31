"""Read-only Windows USB inventory, including receivers with no driver.

SetupAPI enumerates present devices without opening a radio. No subprocess,
administrator access, driver change or libusb dependency is needed. The short
cache avoids repeating native enumeration for every widget in one refresh.
"""

import ctypes as c
import os
import re
import threading
import time


_ID = re.compile(r"^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(?:&MI_([0-9A-F]{2}))?\\", re.I)
_lock = threading.Lock()
_cached = ()
_at = 0.0


def _native():
    if os.name != "nt":
        return []

    class Guid(c.Structure):
        _fields_ = [("a", c.c_uint32), ("b", c.c_uint16), ("d", c.c_uint16), ("e", c.c_ubyte * 8)]

    class Info(c.Structure):
        _fields_ = [("size", c.c_uint32), ("guid", Guid), ("node", c.c_uint32), ("reserved", c.c_size_t)]

    api = c.WinDLL("setupapi", use_last_error=True)
    cm = c.WinDLL("cfgmgr32")
    ptr, u32, text = c.c_void_p, c.c_uint32, c.c_wchar_p
    get = api.SetupDiGetClassDevsW
    get.argtypes, get.restype = (ptr, text, ptr, u32), ptr
    enum = api.SetupDiEnumDeviceInfo
    enum.argtypes, enum.restype = (ptr, u32, c.POINTER(Info)), c.c_int
    identity = api.SetupDiGetDeviceInstanceIdW
    identity.argtypes, identity.restype = (ptr, c.POINTER(Info), text, u32, ptr), c.c_int
    prop = api.SetupDiGetDeviceRegistryPropertyW
    prop.argtypes, prop.restype = (ptr, c.POINTER(Info), u32, ptr, ptr, u32, ptr), c.c_int
    close = api.SetupDiDestroyDeviceInfoList
    close.argtypes, close.restype = (ptr,), c.c_int
    status = cm.CM_Get_DevNode_Status
    status.argtypes, status.restype = (c.POINTER(u32), c.POINTER(u32), u32, u32), u32
    parent = cm.CM_Get_Parent
    parent.argtypes, parent.restype = (c.POINTER(u32), u32, u32), u32
    node_id = cm.CM_Get_Device_IDW
    node_id.argtypes, node_id.restype = (u32, text, u32, u32), u32
    handle = get(None, "USB", None, 0x02 | 0x04)  # PRESENT | ALLCLASSES
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    found = []
    try:
        for index in range(4096):
            info = Info()
            info.size = c.sizeof(info)
            if not enum(handle, index, c.byref(info)):
                if c.get_last_error() != 259:  # ERROR_NO_MORE_ITEMS
                    raise c.WinError(c.get_last_error())
                break
            buffer = c.create_unicode_buffer(2048)
            if not identity(handle, c.byref(info), buffer, len(buffer), None):
                continue
            instance = buffer.value
            if not _ID.match(instance):
                continue

            def value(key):
                buf = c.create_unicode_buffer(2048)
                return buf.value if prop(handle, c.byref(info), key, None, buf, c.sizeof(buf), None) else ""

            state, problem, parent_node = u32(), u32(), u32()
            code = problem.value if status(c.byref(state), c.byref(problem), info.node, 0) == 0 else -1
            parent_id = ""
            if parent(c.byref(parent_node), info.node, 0) == 0:
                buf = c.create_unicode_buffer(2048)
                if node_id(parent_node, buf, len(buf), 0) == 0:
                    parent_id = buf.value
            found.append({"instance": instance, "parent": parent_id,
                          "label": value(12) or value(0), "driver": value(4), "kind": value(7),
                          "location": value(13), "problem": code})
    finally:
        close(handle)
    return found


def normalize(rows):
    """Keep interface zero once for composite radios; exclude their HID sibling."""
    parents = {str(row.get("parent", "")).upper() for row in rows
               if (match := _ID.match(str(row.get("instance", "")))) and match[3] == "00"}
    found = []
    for row in rows:
        instance = str(row.get("instance", ""))
        match = _ID.match(instance)
        if not match or match[3] not in (None, "00") or instance.upper() in parents:
            continue
        origin = str(row.get("parent", "")) if match[3] else instance
        serial = origin.rsplit("\\", 1)[-1] if _ID.match(origin) else ""
        # Windows synthesizes an attachment ID when a device has no serial.
        if "&" in serial:
            serial = ""
        driver, problem = str(row.get("driver", "")), row.get("problem", -1)
        found.append({"usb_id": (match[1] + ":" + match[2]).lower(),
                      "label": str(row.get("label", ""))[:160], "port": instance,
                      "serial": serial[:256], "driver": driver, "problem": problem,
                      "ready": problem == 0 and driver.lower() in ("winusb", "libusbk", "libusb0"),
                      "location": str(row.get("location", ""))[:160]})
    return sorted(found, key=lambda row: row["port"])


def usb_rows(*, refresh=False):
    """Every USB device and interface present, as Windows lists them."""
    global _cached, _at
    with _lock:
        now = time.monotonic()
        if refresh or not _at or now - _at >= 2.0:
            try:
                _cached = tuple(_native())
            except OSError:
                _cached = ()
            _at = now
        return [dict(row) for row in _cached]


def usb_devices(*, refresh=False):
    return normalize(usb_rows(refresh=refresh))


def problem_words(row):
    if row.get("problem") == 28 or not row.get("driver"):
        return "USB detected; install the WinUSB driver for this receiver with Zadig."
    if row.get("problem"):
        return "USB detected; Windows reports device error %s. Check Device Manager." % row["problem"]
    if not row.get("ready"):
        return "USB detected; the %s driver is not an SDR USB driver. Select WinUSB for this receiver in Zadig." % row["driver"]
    return "WinUSB/libusb driver present; use Check to verify reception."
