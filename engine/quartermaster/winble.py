"""Passive Bluetooth Low Energy observations from the Windows advertisement watcher."""

import ctypes as c
import threading
import time
from uuid import UUID

from . import faults
from .wifi import ScanUnavailable


def adapters():
    api = c.WinDLL("bthprops.cpl")
    ptr = c.c_void_p
    first, next_radio, finish = api.BluetoothFindFirstRadio, api.BluetoothFindNextRadio, api.BluetoothFindRadioClose
    first.argtypes, first.restype = (ptr, c.POINTER(ptr)), ptr
    next_radio.argtypes, next_radio.restype = (ptr, c.POINTER(ptr)), c.c_int
    finish.argtypes, finish.restype = (ptr,), c.c_int
    close = c.WinDLL("kernel32").CloseHandle
    close.argtypes, close.restype = (ptr,), c.c_int
    size, radio = c.c_uint32(4), ptr()
    handle = first(c.byref(size), c.byref(radio))
    if not handle:
        return []
    found = []
    try:
        while True:
            close(radio)
            found.append({"name": str(len(found) + 1), "label": "Windows Bluetooth"})
            if not next_radio(handle, c.byref(radio)):
                return found
    finally:
        finish(handle)


def record(event):
    advert = event.advertisement
    address = event.bluetooth_address.to_bytes(6, "big").hex(":").upper()
    services, appearance = {}, None
    for section in advert.data_sections:
        kind, data = section.data_type, bytes(section.data)
        width = {0x16: 2, 0x20: 4, 0x21: 16}.get(kind, 0)
        if width and len(data) >= width:
            identifier = (str(UUID(bytes=data[:width][::-1])) if width == 16 else
                          "%08x-0000-1000-8000-00805f9b34fb" % int.from_bytes(data[:width], "little"))
            services[identifier] = data[width:]
        if kind == 0x19 and len(data) == 2:
            appearance = int.from_bytes(data, "little")
    return {"address": address, "address_type": int(event.bluetooth_address_type != 0),
            "rssi": event.raw_signal_strength_in_dbm, "name": advert.local_name,
            "uuids": [str(identifier) for identifier in advert.service_uuids],
            "manufacturer": {item.company_id: bytes(item.data) for item in advert.manufacturer_data},
            "service_data": services, "tx_power": event.transmit_power_level_in_dbm,
            "appearance": appearance, "classic": False}


class WindowsBleScanner:
    name = "BLE"

    def __init__(self):
        self.watcher = None
        self.token = None
        self.pending = {}
        self.lock = threading.Lock()

    def _received(self, watcher, event):
        try:
            if event.is_anonymous or not event.bluetooth_address or event.raw_signal_strength_in_dbm == -127:
                return
            item = record(event)
        except (OSError, ValueError, OverflowError):
            faults.note("Reading a Windows Bluetooth advertisement")
            return
        with self.lock:
            if self.watcher is not watcher:
                return
            address = item["address"]
            if len(self.pending) >= 4096 and address not in self.pending:
                return
            previous = self.pending.get(address)
            if previous:
                item["name"] = item["name"] or previous["name"]
                item["uuids"] = list(dict.fromkeys(previous["uuids"] + item["uuids"]))
                item["manufacturer"] = previous["manufacturer"] | item["manufacturer"]
                item["service_data"] = previous["service_data"] | item["service_data"]
            self.pending[address] = item

    def scan(self):
        try:
            from winrt.windows.devices.bluetooth.advertisement import (BluetoothLEAdvertisementWatcher,
                                                                        BluetoothLEAdvertisementWatcherStatus)
        except ImportError as exc:
            raise ScanUnavailable("Reinstall Quartermaster's Windows Bluetooth dependencies") from exc
        try:
            if self.watcher is None:
                watcher = self.watcher = BluetoothLEAdvertisementWatcher()
                self.token = watcher.add_received(lambda _, event: self._received(watcher, event))
                watcher.start()
                # WinRT can return from start while the radio is still starting.
                deadline = time.monotonic() + 2
                while watcher.status == BluetoothLEAdvertisementWatcherStatus.CREATED and time.monotonic() < deadline:
                    time.sleep(0.05)
            if self.watcher.status != BluetoothLEAdvertisementWatcherStatus.STARTED:
                raise OSError("Bluetooth watcher did not start")
        except (AttributeError, ImportError) as exc:
            self.close()
            raise ScanUnavailable("Reinstall Quartermaster's Windows Bluetooth dependencies") from exc
        except OSError as exc:
            self.close()
            raise ScanUnavailable("Turn on Bluetooth in Windows Settings to scan for BLE devices") from exc
        with self.lock:
            pending, self.pending = self.pending, {}
        return list(pending.values())

    def close(self):
        with self.lock:
            watcher, self.watcher = self.watcher, None
            self.pending = {}
        if watcher is not None:
            try:
                if self.token is not None:
                    watcher.remove_received(self.token)
                watcher.stop()
            except OSError:
                pass
        self.token = None
