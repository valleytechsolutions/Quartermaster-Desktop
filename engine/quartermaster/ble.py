"""Bluetooth discovery. It never connects to or pairs with a device."""

from contextlib import suppress
import hashlib
import os
from threading import RLock
import time

from . import faults
from .bluetooth_health import DiscoveryHealth
from .wifi import ScanUnavailable

RESTART_SECONDS = 5.0
OBSERVATION_LIMIT = 20000
MIN_POLL_IDLE = 0.05


def fresh_observation(item, previous):
    """Keep bounded fingerprints of reception, including changed metadata at the same RSSI."""
    address = item.get("address")
    if not address:
        return False
    fields = (item.get("address_type", 1), bool(item.get("classic")), item.get("name") or "",
              tuple(sorted(str(value) for value in item.get("uuids") or ())),
              tuple(sorted((int(key), bytes(value)) for key, value in (item.get("manufacturer") or {}).items())),
              tuple(sorted((str(key), bytes(value)) for key, value in (item.get("service_data") or {}).items())),
              bytes(item.get("raw_ad") or b""), item.get("tx_power"), item.get("appearance"))
    stamp = (item["rssi"], hashlib.blake2s(repr(fields).encode("utf-8", "replace"), digest_size=16).digest())
    if previous.get(address) == stamp:
        return False
    previous.pop(address, None)
    if len(previous) >= OBSERVATION_LIMIT:
        previous.pop(next(iter(previous)))
    previous[address] = stamp
    return True


def poll_delay(interval, began, now):
    """Honor the start-to-start cadence while leaving an idle period under load."""
    interval = max(0.0, float(interval))
    return max(min(interval, MIN_POLL_IDLE), interval - max(0.0, now - began))


def controller_identity(path, properties):
    address = str(properties.get("Address", ""))
    return (str(path), address) if address else None


def scanner():
    if os.name == "nt":
        from .winble import WindowsBleScanner
        return WindowsBleScanner()
    return BleScanner()


def ble_refusal(name, text=""):
    """A short, fixable reason BlueZ refused to power on or start discovery."""
    name, text = str(name or ""), str(text or "").lower()
    if name.endswith((".ServiceUnknown", ".NameHasNoOwner")):
        return "Bluetooth service is not running: run  sudo systemctl enable --now bluetooth"
    if name.endswith(".Blocked") or "rfkill" in text or "blocked" in text:
        return "Bluetooth is switched off: run  sudo rfkill unblock bluetooth"
    if name.endswith((".AccessDenied", ".NotPermitted", ".NotAuthorized")):
        return "No Bluetooth permission: reboot once after installing"
    if name.endswith(".NotReady"):
        return "Bluetooth adapter is not ready: run  sudo rfkill unblock bluetooth"
    return "Bluetooth refused the scan (%s)" % (name.rsplit(".", 1)[-1] or "unknown")


class BleScanner:
    """An owned BlueZ discovery lease with bounded, controller-specific quiet recovery.

    A private connection releases only our discovery session. Desktop may supply
    a shared read-only object snapshot to avoid rereading it for every adapter.
    """

    name = "BLE"

    def __init__(self, dbus_module=None, *, adapter_path=None, classic=False,
                 clock=time.monotonic, active=lambda: True):
        self.dbus = dbus_module
        self.bus = self.adapter = self.manager = None
        self.adapter_path = adapter_path
        self.classic = classic
        self.started = False
        self.clock, self._active = clock, active
        self._lock = RLock()
        self._generation = 0
        self._identity = None
        self._expected = None
        self._ever_started = False
        self._retry_at = 0.0
        self._renewed_at = None
        self._error = "Bluetooth discovery is restarting"
        self._observations = {}
        self.health = DiscoveryHealth(clock=clock, active=lambda: self._active())

    def set_active(self, active):
        """Bind the owning worker's stop event before it starts polling."""
        self._active = active

    def _guard(self, generation):
        if generation != self._generation or not self._active():
            raise ScanUnavailable("Bluetooth discovery stopped")

    def _module(self):
        if self.dbus is None:
            try:
                import dbus
            except ImportError as exc:
                raise ScanUnavailable("BLE needs python3-dbus") from exc
            self.dbus = dbus
        return self.dbus

    def open(self, *, objects=None, generation=None):
        """Acquire our own lease, retaining the selected physical controller on retries."""
        with self._lock:
            generation = self._generation if generation is None else generation
            self._guard(generation)
            if self.started:
                return self
            if self.clock() < self._retry_at:
                raise ScanUnavailable(self._error)
        dbus, bus = self._module(), None
        try:
            bus = dbus.SystemBus(private=True)
            manager = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
            if objects is None:
                objects = manager.GetManagedObjects(byte_arrays=True, timeout=4)
            self._guard(generation)
            path = self.adapter_path or next((str(p) for p, ifaces in objects.items()
                                              if "org.bluez.Adapter1" in ifaces), None)
            if path is None or "org.bluez.Adapter1" not in objects.get(path, {}):
                raise ScanUnavailable("No Bluetooth adapter found")
            adapter = dbus.Interface(bus.get_object("org.bluez", path), "org.bluez.Adapter1")
            properties = dbus.Interface(bus.get_object("org.bluez", path), "org.freedesktop.DBus.Properties")
            # Recheck a shared snapshot before issuing any mutating calls.
            props = properties.GetAll("org.bluez.Adapter1", timeout=4)
            self._guard(generation)
            identity = controller_identity(path, props)
            if self._expected is not None and identity != self._expected:
                raise ScanUnavailable("Selected Bluetooth radio changed. Waiting for its assignment.")
            if not props.get("Powered", False):
                if self._ever_started:
                    raise ScanUnavailable("Bluetooth is switched off. Enable it in system settings.")
                self._guard(generation)
                properties.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True), timeout=4)
            self._guard(generation)
            adapter.SetDiscoveryFilter({"Transport": dbus.String("auto" if self.classic else "le"),
                                        "DuplicateData": dbus.Boolean(True)}, timeout=4)
            self._guard(generation)
            adapter.StartDiscovery(timeout=4)
            with self._lock:
                self._guard(generation)
                self.bus, self.manager, self.adapter_path, self.adapter = bus, manager, path, adapter
                self._identity = self._expected = identity
                self.started = self._ever_started = True
                self._retry_at = 0.0
                self.health.begin(identity)
            return self
        except dbus.exceptions.DBusException as exc:
            message = ble_refusal(exc.get_dbus_name(), str(exc))
            self._retry(generation, message)
            raise ScanUnavailable(message) from exc
        except ScanUnavailable as exc:
            self._retry(generation, str(exc))
            raise
        finally:
            if bus is not None and bus is not self.bus:
                with suppress(Exception):
                    bus.close()

    def _retry(self, generation, message):
        with self._lock:
            if generation == self._generation:
                self._retry_at, self._error = self.clock() + RESTART_SECONDS, message

    def scan(self, *, objects=None):
        generation = self._generation
        self._guard(generation)
        opened = not self.started
        snapshot_before_open = opened and objects is not None
        if not self.started:
            self.open(objects=objects, generation=generation)
        manager = self.manager
        try:
            if objects is None:
                objects = manager.GetManagedObjects(byte_arrays=True, timeout=4)
        except self.dbus.exceptions.DBusException as exc:
            self._close_discovery(expected_generation=generation)
            raise ScanUnavailable("Bluetooth service stopped") from exc
        self._guard(generation)
        props = objects.get(self.adapter_path, {}).get("org.bluez.Adapter1", {})
        identity = controller_identity(self.adapter_path, props)
        if not props or (self._identity is not None and identity != self._identity):
            self._close_discovery(stop=False, expected_generation=generation)
            raise ScanUnavailable("Selected Bluetooth radio changed. Waiting for its assignment.")
        if not snapshot_before_open and not props.get("Powered", True):
            self._close_discovery(expected_generation=generation)
            raise ScanUnavailable("Bluetooth is switched off. Enable it in system settings.")
        if not snapshot_before_open and not props.get("Discovering", True):
            now = self.clock()
            if self._renewed_at is None or now - self._renewed_at >= RESTART_SECONDS:
                self._renewed_at = now
                self._renew_discovery(generation)
            return []
        seen = []
        prefix = str(self.adapter_path).rstrip("/") + "/"
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if not device or not str(path).startswith(prefix) or "RSSI" not in device:
                continue
            try:
                record = self._record(device)
            except Exception:
                faults.note("Reading a Bluetooth device")
                continue
            with self._lock:
                self._guard(generation)
                if fresh_observation(record, self._observations):
                    self.health.observed()
            seen.append(record)
        self._guard(generation)
        if self._identity is not None and self.health.quiet_due():
            try:
                self._renew_discovery(generation)
            except Exception:
                self.health.restarted(False)
                raise
            else:
                self.health.restarted(True)
        return seen

    def _renew_discovery(self, generation):
        """Renew only this private lease, after verifying its physical identity."""
        self._guard(generation)
        bus, path, target = self.bus, self.adapter_path, self._identity
        try:
            properties = self.dbus.Interface(bus.get_object("org.bluez", path), "org.freedesktop.DBus.Properties")
            props = properties.GetAll("org.bluez.Adapter1", timeout=4)
        except self.dbus.exceptions.DBusException as exc:
            self._close_discovery(expected_generation=generation)
            raise ScanUnavailable("Bluetooth service stopped") from exc
        self._guard(generation)
        if target is not None and controller_identity(path, props) != target:
            self._close_discovery(stop=False, expected_generation=generation)
            raise ScanUnavailable("Selected Bluetooth radio changed. Waiting for its assignment.")
        if not props.get("Powered", False):
            self._close_discovery(expected_generation=generation)
            raise ScanUnavailable("Bluetooth is switched off. Enable it in system settings.")
        token = self._close_discovery(expected_generation=generation)
        self.open(generation=token)

    def recovery_status(self):
        return dict(self.health.status(), discovery_active=bool(self.started))

    @staticmethod
    def _record(device):
        manufacturer = {int(k): bytes(v) for k, v in device.get("ManufacturerData", {}).items()}
        service_data = {str(k): bytes(v) for k, v in device.get("ServiceData", {}).items()}
        uuids = [str(u) for u in device.get("UUIDs", [])]
        name = str(device.get("Name", "")) if "Name" in device else ""
        return {"address": str(device.get("Address", "")).upper(),
                "address_type": 0 if str(device.get("AddressType", "random")) == "public" else 1,
                "rssi": int(device["RSSI"]), "name": name, "uuids": uuids,
                "manufacturer": manufacturer, "service_data": service_data,
                "tx_power": int(device["TxPower"]) if "TxPower" in device else None,
                "appearance": int(device["Appearance"]) if "Appearance" in device else None,
                "classic": "Class" in device and str(device.get("AddressType", "")) == "public"
                and not device.get("ManufacturerData") and not device.get("ServiceData")}

    def _close_discovery(self, *, stop=True, expected_generation=None):
        with self._lock:
            if expected_generation is not None:
                self._guard(expected_generation)
            self._generation += 1
            token = self._generation
            bus, adapter, started = self.bus, self.adapter, self.started
            self.started = False
            self.bus = self.adapter = self.manager = None
        if stop and started and adapter is not None:
            with suppress(Exception):
                adapter.StopDiscovery(timeout=3)
        if bus is not None:
            with suppress(Exception):
                bus.close()
        return token

    def close(self, *, stop=True):
        self._close_discovery(stop=stop)
        with self._lock:
            self._expected = self._identity = None
            self._observations.clear()
            self._retry_at = 0.0
            self._renewed_at = None
            self.health.close()
