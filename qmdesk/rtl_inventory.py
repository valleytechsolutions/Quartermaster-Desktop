"""Isolated Windows descriptor inventory; never opens an RTL receiver for sampling.

ABI: https://github.com/osmocom/rtl-sdr/blob/master/include/rtl-sdr.h
The count and descriptor functions are separate from rtlsdr_open.
"""

import ctypes
import json
from pathlib import Path

MAX_DEVICES = 64
STRING_BYTES = 256
MAX_OUTPUT = 65536


def enumerate_devices(library, *, loader=None):
    """Call only librtlsdr's count and descriptor functions, inside the helper child."""
    path = Path(library).resolve(strict=True)
    if not path.is_file() or path.name.lower() not in ("rtlsdr.dll", "librtlsdr.dll"):
        raise ValueError("RTL-SDR library is unavailable")
    load = loader or ctypes.CDLL
    # Load dependencies beside the explicitly chosen library and in Windows'
    # standard DLL directories, never the process working directory.
    dll = load(str(path), winmode=0x100 | 0x1000)
    count = dll.rtlsdr_get_device_count
    count.argtypes, count.restype = (), ctypes.c_uint32
    strings = dll.rtlsdr_get_device_usb_strings
    strings.argtypes = (ctypes.c_uint32, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p)
    strings.restype = ctypes.c_int
    total = count()
    if not 0 <= total <= MAX_DEVICES:
        raise ValueError("Too many RTL-SDR receivers for a bounded inventory")
    devices = []
    for index in range(total):
        vendor, product, serial = (ctypes.create_string_buffer(STRING_BYTES) for _ in range(3))
        readable = strings(index, vendor, product, serial) == 0
        try:
            value = serial.value.decode("ascii") if readable else ""
        except UnicodeError:
            value, readable = "", False
        if any(ord(char) < 32 or ord(char) > 126 for char in value):
            value, readable = "", False
        devices.append({"index": index, "serial": value, "readable": readable})
    return {"version": 1, "count": total, "devices": devices}


def read_result(payload):
    """Validate a helper result before it can influence receiver selection."""
    if len(payload) > MAX_OUTPUT:
        raise ValueError("RTL-SDR inventory output is too large")
    data = json.loads(payload)
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Invalid RTL-SDR inventory")
    total, devices = data.get("count"), data.get("devices")
    if type(total) is not int or not 0 <= total <= MAX_DEVICES or not isinstance(devices, list) or len(devices) != total:
        raise ValueError("Invalid RTL-SDR device count")
    result = []
    for index, row in enumerate(devices):
        if not isinstance(row, dict) or type(row.get("index")) is not int or row["index"] != index or \
                type(row.get("readable")) is not bool or not isinstance(row.get("serial"), str):
            raise ValueError("Invalid RTL-SDR device identity")
        value = row["serial"]
        if len(value) >= STRING_BYTES or any(ord(char) < 32 or ord(char) > 126 for char in value):
            raise ValueError("Invalid RTL-SDR serial")
        if row["readable"]:
            result.append((index, value))
    return total, result


def main(library, output):
    """Write bounded JSON to an explicit parent-owned file, including in windowed executables."""
    if not output:
        return 2
    try:
        result = enumerate_devices(library)
        payload = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
        if len(payload) > MAX_OUTPUT:
            return 1
        Path(output).write_text(payload, encoding="ascii")
        return 0
    except (OSError, ValueError, AttributeError):
        return 1
