"""Passive Bluetooth discovery on every adapter, with independent recovery.

The first adapter stays on Low Energy; extra adapters also listen for classic
Bluetooth. An adapter alone listens for classic Bluetooth ten seconds in every
minute: looking for both all the time would halve what it hears of Low Energy. Each private connection owns one discovery lease. A shared inventory
read avoids fetching the full BlueZ device cache once for every adapter.
"""

from contextlib import suppress
from threading import RLock
import time

from quartermaster.ble import BleScanner, ble_refusal, controller_identity
from quartermaster.bluetooth_health import DiscoveryHealth
from quartermaster.wifi import ScanUnavailable

CHECK_SECONDS = 5.0
CLASSIC_EVERY, CLASSIC_SECONDS = 60.0, 10.0      # one adapter alone: its turns at classic Bluetooth
HEALTH_HISTORY_LIMIT = 64


class AllBle:
    """A drop-in for the engine's BleScanner: open(), scan() and close()."""

    name = "BLE"

    def __init__(self, dbus_module=None, clock=time.monotonic, active=lambda: True):
        self._dbus, self.clock, self._active = dbus_module, clock, active
        self.started = False
        self.bus = self.manager = None
        self.adapters = {}
        self.errors = {}
        self._sessions = {}
        self._health = {}
        self._checked = -1e9
        self._opened = clock()
        self._generation = 0
        self._lock = RLock()

    def _module(self):
        if self._dbus is None:
            try:
                import dbus
            except ImportError as exc:
                raise ScanUnavailable("Bluetooth needs python3-dbus") from exc
            self._dbus = dbus
        return self._dbus

    def set_active(self, active):
        self._active = active

    def _classic(self, place, count, now):
        """Whether the adapter at this place in the list also listens for classic Bluetooth now."""
        if count > 1:
            return place > 0
        return (now - self._opened) % CLASSIC_EVERY >= CLASSIC_EVERY - CLASSIC_SECONDS

    def _guard(self, generation):
        if generation != self._generation or not self._active():
            raise ScanUnavailable("Bluetooth discovery stopped")

    def open(self):
        generation = self._generation
        self._guard(generation)
        if self.started:
            return self
        dbus, bus = self._module(), None
        try:
            bus = dbus.SystemBus(private=True)
            manager = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
            objects = manager.GetManagedObjects(byte_arrays=True, timeout=4)
            with self._lock:
                self._guard(generation)
                self.bus, self.manager = bus, manager
                self.started = True
            self._look(objects, generation, force=True)
            if not self._sessions:
                raise ScanUnavailable("No Bluetooth adapter found")
            for path, session in list(self._sessions.items()):
                self._guard(generation)
                try:
                    session.open(objects=objects)
                except ScanUnavailable as exc:
                    self._result(path, session, str(exc), generation)
                else:
                    self._result(path, session, "", generation)
            self._guard(generation)
            return self
        except dbus.exceptions.DBusException as exc:
            raise ScanUnavailable(ble_refusal(exc.get_dbus_name(), str(exc))) from exc
        except Exception:
            if generation == self._generation:
                self._disconnect()
            raise
        finally:
            if bus is not None and bus is not self.bus:
                with suppress(Exception):
                    bus.close()

    def _look(self, objects, generation, *, force=False):
        """Reconcile adapters; never renew a removed controller through its old path."""
        self._guard(generation)
        now = self.clock()
        if not force and now - self._checked < CHECK_SECONDS:
            return
        found = {str(path): ifaces["org.bluez.Adapter1"] for path, ifaces in objects.items()
                 if "org.bluez.Adapter1" in ifaces}
        order = sorted(found)
        retired, reconfigured = [], []
        with self._lock:
            self._guard(generation)
            self._checked = now
            for path in list(self._sessions):
                session = self._sessions[path]
                props = found.get(path)
                identity = controller_identity(path, props or {})
                replaced = session._identity is not None and session._identity != identity
                if props is None or replaced:
                    retired.append(self._sessions.pop(path))
                    self.adapters.pop(path, None)
                    self.errors.pop(path, None)
            for place, path in enumerate(order):
                classic = self._classic(place, len(order), now)
                session = self._sessions.get(path)
                if session is not None and session.classic != classic:
                    # Reconfigure its owned lease while preserving its budget.
                    session.classic = classic
                    reconfigured.append(session)
                if session is None:
                    session = BleScanner(dbus_module=self._dbus, adapter_path=path, classic=classic,
                                         clock=self.clock,
                                         active=lambda token=generation: token == self._generation and self._active())
                    if path not in self._health:
                        if len(self._health) >= HEALTH_HISTORY_LIMIT:
                            stale = next((key for key in self._health if key not in found), None)
                            if stale is not None:
                                self._health.pop(stale)
                        self._health[path] = DiscoveryHealth(
                            clock=self.clock,
                            active=lambda token=generation: token == self._generation and self._active())
                    session.health = self._health[path]
                    self._sessions[path] = session
                    self.adapters[path] = {"name": path.rsplit("/", 1)[-1], "classic": classic,
                                           "discovering": False, "restarts": 0, "error": ""}
                self.adapters[path].update(classic=classic, turns=len(order) == 1)
        for session in retired:
            # Closing our private client releases its old lease. Do not send
            # StopDiscovery to an object now occupied by another radio.
            session._close_discovery(stop=False)
            session._observations.clear()
        for session in reconfigured:
            session._close_discovery()
            session.turning = True          # a planned change, not a fault to count
            self._guard(generation)

    def _result(self, path, session, error, generation):
        with self._lock:
            self._guard(generation)
            if self._sessions.get(path) is not session:
                return
            status = self.adapters[path]
            status["discovering"], status["error"] = bool(session.started), error
            if error:
                self.errors[path] = error
            else:
                self.errors.pop(path, None)

    def scan(self):
        generation = self._generation
        self._guard(generation)
        if not self.started:
            self.open()
        manager = self.manager
        try:
            objects = manager.GetManagedObjects(byte_arrays=True, timeout=4)
        except self._dbus.exceptions.DBusException as exc:
            self._guard(generation)
            self._disconnect()
            raise ScanUnavailable("Bluetooth service stopped") from exc
        self._guard(generation)
        self._look(objects, generation)
        best, available = {}, False
        for path, session in list(self._sessions.items()):
            self._guard(generation)
            old_generation, was_started = session._generation, session.started
            try:
                records = session.scan(objects=objects)
                self._guard(generation)
                self._result(path, session, "", generation)
                if session.started and (old_generation != session._generation or not was_started):
                    self.adapters[path]["restarts"] += not getattr(session, "turning", False)
                    session.turning = False
                available = available or session.started
                for record in records:
                    held = best.get(record["address"])
                    if held is None or record["rssi"] > held["rssi"]:
                        best[record["address"]] = record
            except ScanUnavailable as exc:
                self._result(path, session, str(exc), generation)
            finally:
                records = None
        self._guard(generation)
        if not available:
            raise ScanUnavailable(next(iter(self.errors.values()), "") or "No Bluetooth adapter is scanning")
        return list(best.values())

    def _disconnect(self):
        """Drop transport after a service failure, retaining per-session budgets."""
        with self._lock:
            bus = self.bus
            self.started = False
            self.bus = self.manager = None
            sessions = list(self._sessions.values())
            self._checked = -1e9
        for session in sessions:
            session._close_discovery(stop=False)
        if bus is not None:
            with suppress(Exception):
                bus.close()

    def close(self):
        with self._lock:
            self._generation += 1
            bus, sessions = self.bus, list(self._sessions.values())
            policies = list(self._health.values())
            self.started = False
            self.bus = self.manager = None
            self._sessions = {}
            self._health = {}
            self.adapters = {}
            self.errors = {}
            self._checked = -1e9
        for session in sessions:
            session.close()
        for policy in policies:
            policy.close()
        if bus is not None:
            with suppress(Exception):
                bus.close()

    def status(self):
        """Adapter modes and bounded recovery counters, without observed device data."""
        with self._lock:
            return [dict(status, health=self._sessions[path].recovery_status())
                    for path, status in self.adapters.items()]
