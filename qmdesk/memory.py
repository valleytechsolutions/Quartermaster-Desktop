"""Occasional, local-only memory samples for trimming disposable UI data."""

import os
from pathlib import Path


def linux_memory(path=Path("/proc/meminfo")):
    sizes = {}
    with path.open(encoding="ascii") as stream:
        for line in stream:
            name, _, value = line.partition(":")
            if name in ("MemAvailable", "MemTotal"):
                sizes[name] = int(value.split()[0]) * 1024
            if len(sizes) == 2:
                break
    return sizes["MemAvailable"], sizes["MemTotal"]


def windows_memory():
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                    ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                    ("other", ctypes.c_uint64 * 5)]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("Memory status unavailable")
    return status.available, status.total


def sample():
    try:
        return windows_memory() if os.name == "nt" else linux_memory()
    except (AttributeError, OSError, KeyError, ValueError, IndexError):
        return None


def low(sample, previous):
    """Use a higher recovery threshold so small changes cannot repeatedly flush the caches."""
    if sample is None:
        return previous
    available, total = sample
    if total <= 0 or not 0 <= available <= total:
        return previous
    threshold = min(total // 10, 1024 * 1024 * 1024)
    return available < (threshold * 3 // 2 if previous else threshold)
