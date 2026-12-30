"""Local NTRIP settings; Windows protects the saved password with user-scoped DPAPI."""
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile

from .prefs import PATH as PREFS_PATH

PATH = Path(PREFS_PATH).with_name("rtk.json")
DEFAULTS = {"enabled": False, "host": "", "port": 2101, "mountpoint": "", "username": "",
            "password": "", "tls": True, "send_gga": True}


def validated(values):
    if not isinstance(values, dict):
        raise ValueError("Invalid RTK settings")
    result = dict(DEFAULTS)
    for key in ("enabled", "tls", "send_gga"):
        result[key] = values.get(key, DEFAULTS[key]) is True
    for key in ("host", "mountpoint", "username", "password"):
        value = values.get(key, "")
        if not isinstance(value, str) or len(value) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Invalid %s" % key)
        try:
            value.encode("utf-8")
        except UnicodeError:
            raise ValueError("Invalid %s" % key) from None
        result[key] = value if key == "password" else value.strip()
    result["mountpoint"] = result["mountpoint"].lstrip("/")
    if result["host"] and not re.fullmatch(r"[A-Za-z0-9_.:\[\]-]+", result["host"]):
        raise ValueError("Enter a hostname or IP address, without a URL or path")
    host = result["host"]
    if ":" in host or "[" in host or "]" in host:
        address = host[1:-1] if host.startswith("[") and host.endswith("]") else host
        try:
            ipaddress.IPv6Address(address)
        except ValueError:
            raise ValueError("Enter a valid IPv6 address, with the port in the separate port field") from None
    if ":" in result["username"]:
        raise ValueError("The NTRIP username cannot contain a colon")
    port = values.get("port", 2101)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    result["port"] = port
    if result["enabled"] and not (result["host"] and result["mountpoint"]):
        raise ValueError("Enter the correction caster and mountpoint before enabling RTK corrections")
    return result


def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel = ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def load(path=PATH):
    try:
        values = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(values, dict):
            raise ValueError("Invalid settings")
        protected = values.pop("protected_password", "")
        if protected:
            if os.name != "nt":
                raise ValueError("Windows credentials need to be entered on this computer")
            values["password"] = _dpapi(base64.b64decode(protected, validate=True), False).decode("utf-8")
        return validated(values)
    except (OSError, ValueError, TypeError, UnicodeError):
        return dict(DEFAULTS)


def save(values, path=PATH):
    values = validated(values)
    saved = dict(values)
    if os.name == "nt":
        secret = saved.pop("password")
        saved["protected_password"] = base64.b64encode(_dpapi(secret.encode("utf-8"), True)).decode("ascii") if secret else ""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(saved, output, indent=2)
            output.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return values
