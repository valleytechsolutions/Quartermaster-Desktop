"""Bluetooth on every adapter at once, and kept scanning.

The engine's scanner starts BlueZ discovery on the first adapter and reads what it hears. This one does the same on
every adapter plugged in (a long-range USB dongle as well as the laptop's own), picks up an adapter plugged in
during the drive, and starts discovery again whenever it stops: after the adapter is switched off and on, after a
suspend, or when BlueZ restarts. Each device is reported once a read, at its strongest.

The first adapter listens for Low Energy only, without a break. With two or more, the others also listen for classic
Bluetooth (BlueZ takes turns between the two on those), so classic devices are found without the first adapter ever
leaving Low Energy. It never connects to or pairs with anything. No Qt here."""

import time

from quartermaster import faults
from quartermaster.ble import BleScanner, ble_refusal
from quartermaster.wifi import ScanUnavailable

CHECK_SECONDS = 5.0          # how often the adapters are looked over: new ones, gone ones, discovery stopped


class AllBle:
    """A drop-in for the engine's BleScanner: open(), scan() and close()."""

    name = "BLE"

    def __init__(self, dbus_module=None, clock=time.monotonic):
        self._dbus = dbus_module
        self.clock = clock
        self.started = False
        self.bus = self.manager = None
        self.adapters = {}       # path: {"name", "classic", "discovering", "restarts", "error"}
        self.errors = {}         # path: why it does not scan
        self._checked = -1e9

    # BlueZ
    def _module(self):
        if self._dbus is None:
            try:
                import dbus
            except ImportError as exc:
                raise ScanUnavailable("Bluetooth needs python3-dbus") from exc
            self._dbus = dbus
        return self._dbus

    def open(self):
        dbus = self._module()
        try:
            bus = dbus.SystemBus()
            manager = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
            objects = manager.GetManagedObjects()
        except dbus.exceptions.DBusException as exc:
            name = str(exc.get_dbus_name() or "")
            if "AccessDenied" in name:
                raise ScanUnavailable(ble_refusal(name)) from exc
            raise ScanUnavailable("Bluetooth service (bluetoothd) is not running") from exc
        self.bus, self.manager = bus, manager
        self._look(objects, force=True)
        if not self.adapters:
            self.bus = self.manager = None
            why = next(iter(self.errors.values()), "") or "No Bluetooth adapter found"
            raise ScanUnavailable(why)
        self.started = True
        return self

    def _iface(self, path, name):
        dbus = self._dbus
        return dbus.Interface(self.bus.get_object("org.bluez", path), name)

    def _start(self, path, classic, powered=True):
        """Power the adapter on if needed and start discovery. True when it is discovering."""
        dbus = self._dbus
        try:
            if not powered:
                props = self._iface(path, "org.freedesktop.DBus.Properties")
                props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))
            adapter = self._iface(path, "org.bluez.Adapter1")
            adapter.SetDiscoveryFilter({"Transport": dbus.String("auto" if classic else "le"),
                                        "DuplicateData": dbus.Boolean(True)})
            adapter.StartDiscovery()
        except dbus.exceptions.DBusException as exc:
            name = str(exc.get_dbus_name() or "")
            if "InProgress" not in name:
                self.errors[path] = ble_refusal(name, str(exc))
                return False
        self.errors.pop(path, None)
        return True

    def _look(self, objects, force=False):
        """Adapters plugged in or out, and discovery that stopped: started again."""
        now = self.clock()
        if not force and now - self._checked < CHECK_SECONDS:
            return
        self._checked = now
        found = {str(path): props for path, ifaces in objects.items()
                 for name, props in ifaces.items() if name == "org.bluez.Adapter1"}
        for path in [p for p in self.adapters if p not in found]:
            self.adapters.pop(path)          # unplugged
        for path in [p for p in self.errors if p not in found]:
            self.errors.pop(path)
        order = sorted(found)
        for path in order:
            props = found[path]
            classic = len(order) > 1 and path != order[0]
            known = self.adapters.get(path)
            discovering = bool(props.get("Discovering", False))
            if known is not None and known["classic"] == classic and discovering:
                known["discovering"] = True
                continue
            powered = bool(props.get("Powered", False))
            ok = self._start(path, classic, powered)
            if known is None:
                known = self.adapters[path] = {"name": path.rsplit("/", 1)[-1], "classic": classic,
                                               "discovering": False, "restarts": 0}
            elif ok:
                known["restarts"] += 1
            known["classic"], known["discovering"] = classic, ok
            known["error"] = self.errors.get(path, "")

    # What the engine calls
    def scan(self):
        if not self.started:
            self.open()
        dbus = self._dbus
        try:
            objects = self.manager.GetManagedObjects()
        except dbus.exceptions.DBusException as exc:
            self.close()
            raise ScanUnavailable("Bluetooth service stopped") from exc
        self._look(objects)
        if not any(a["discovering"] for a in self.adapters.values()):
            raise ScanUnavailable(next(iter(self.errors.values()), "") or "No Bluetooth adapter is scanning")
        mine = tuple(path + "/" for path in self.adapters)
        best = {}
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if not device or "RSSI" not in device or not str(path).startswith(mine):
                continue
            try:
                record = BleScanner._record(device)
            except Exception:
                faults.note("Reading a Bluetooth device")
                continue
            held = best.get(record["address"])
            if held is None or record["rssi"] > held["rssi"]:
                best[record["address"]] = record
        return list(best.values())

    def close(self):
        if self.started and self.bus is not None:
            for path in self.adapters:
                try:
                    self._iface(path, "org.bluez.Adapter1").StopDiscovery()
                except Exception:
                    pass
        self.started = False
        self.bus = self.manager = None
        self.adapters = {}
        self._checked = -1e9

    def status(self):
        """Each adapter: its name, whether it is discovering, Low Energy only or classic too, and any trouble."""
        return [dict(a) for a in self.adapters.values()]
