"""Simulated BlueZ sessions: cached records, owned leases, hotplug and shutdown races."""

from copy import deepcopy
import gc
from threading import Event, Thread
from types import SimpleNamespace
import weakref

import pytest

from qmdesk.bluetooth import AllBle
from quartermaster import ble, engine, recon_engine
from quartermaster.wifi import ScanUnavailable

ADAPTER = "/org/bluez/hci0"
OTHER = "/org/bluez/hci1"
ADDRESS = "02:00:00:00:00:01"


class DBusException(Exception):
    def get_dbus_name(self):
        return self.args[0]


class Snapshot(dict):
    pass


class BlueZ:
    """Each private D-Bus client owns its leases; external discovery stays separate."""

    def __init__(self):
        self.adapters = {ADAPTER: {"Address": ADDRESS, "Powered": True}}
        self.devices, self.buses, self.calls, self.snapshots = {}, [], [], []
        self.external = {ADAPTER}
        self.on_snapshot = self.on_properties = self.on_start = self.on_stop = None
        self.start_error = self.snapshot_error = None
        self.force_stopped = set()
        self.module = SimpleNamespace(SystemBus=self.bus, Interface=lambda proxy, name: proxy,
                                      Boolean=bool, String=str,
                                      exceptions=SimpleNamespace(DBusException=DBusException))

    def bus(self, *, private):
        assert private is True
        bus = Bus(self, len(self.buses))
        self.buses.append(bus)
        return bus

    def snapshot(self):
        if self.on_snapshot:
            self.on_snapshot()
        if self.snapshot_error:
            raise DBusException(self.snapshot_error)
        objects = Snapshot()
        for path, props in self.adapters.items():
            discovering = path not in self.force_stopped and (
                path in self.external or any(path in bus.sessions for bus in self.buses))
            objects[path] = {"org.bluez.Adapter1": dict(props, Discovering=discovering)}
        objects.update({path: {"org.bluez.Device1": deepcopy(device)} for path, device in self.devices.items()})
        self.snapshots.append(weakref.ref(objects))
        return objects

    def device(self, adapter=ADAPTER, address="02:11:22:33:44:55", rssi=-60, data=b"first"):
        path = adapter + "/dev_" + address.replace(":", "_")
        self.devices[path] = {"Address": address, "AddressType": "random", "RSSI": rssi,
                              "ManufacturerData": {65534: data}, "ServiceData": {"180f": b"payload"}}
        return path

    def events(self, operation, path=None):
        return [call for call in self.calls if call[1] == operation and (path is None or call[2] == path)]


class Bus:
    def __init__(self, service, index):
        self.service, self.index = service, index
        self.sessions, self.closed = set(), False

    def get_object(self, service, path):
        assert service == "org.bluez" and not self.closed
        return Interface(self, path)

    def close(self):
        if not self.closed:
            self.service.calls.append((self.index, "close", None))
            self.sessions.clear()
            self.closed = True


class Interface:
    def __init__(self, bus, path):
        self.bus, self.path, self.service = bus, path, bus.service

    def GetManagedObjects(self, **kwargs):
        assert kwargs == {"byte_arrays": True, "timeout": 4}
        assert not self.bus.closed
        return self.service.snapshot()

    def GetAll(self, interface, **kwargs):
        assert interface == "org.bluez.Adapter1" and kwargs == {"timeout": 4}
        self.service.calls.append((self.bus.index, "properties", self.path))
        if self.service.on_properties:
            self.service.on_properties(self)
        if self.path not in self.service.adapters:
            raise DBusException("org.freedesktop.DBus.Error.UnknownObject")
        return dict(self.service.adapters[self.path])

    def Set(self, interface, key, value, **kwargs):
        assert kwargs == {"timeout": 4}
        self.service.calls.append((self.bus.index, "power", self.path, value))
        self.service.adapters[self.path][key] = value

    def SetDiscoveryFilter(self, value, **kwargs):
        assert kwargs == {"timeout": 4}
        assert value["DuplicateData"] is True
        self.service.calls.append((self.bus.index, "filter", self.path, value["Transport"]))

    def StartDiscovery(self, **kwargs):
        assert kwargs == {"timeout": 4}
        self.service.calls.append((self.bus.index, "start", self.path))
        if self.service.start_error:
            raise DBusException(self.service.start_error)
        if not self.service.adapters[self.path]["Powered"]:
            raise DBusException("org.bluez.Error.NotReady")
        if self.path in self.bus.sessions:
            raise DBusException("org.bluez.Error.InProgress")
        self.bus.sessions.add(self.path)
        if self.service.on_start:
            self.service.on_start(self)

    def StopDiscovery(self, **kwargs):
        assert kwargs == {"timeout": 3}
        self.service.calls.append((self.bus.index, "stop", self.path))
        self.bus.sessions.discard(self.path)
        if self.service.on_stop:
            self.service.on_stop(self)


@pytest.fixture(params=[ble.BleScanner, AllBle], ids=["single", "multiple"])
def radio(request, monkeypatch):
    # These follow recovery alone; a lone adapter's turns at classic Bluetooth have their own test below.
    monkeypatch.setattr("qmdesk.bluetooth.CLASSIC_SECONDS", 0.0)
    service, now, active = BlueZ(), [0.0], [True]
    scanner = request.param(dbus_module=service.module, clock=lambda: now[0], active=lambda: active[0])

    def session():
        return scanner if isinstance(scanner, ble.BleScanner) else scanner._sessions[ADAPTER]

    yield SimpleNamespace(service=service, now=now, active=active, scanner=scanner, session=session)
    scanner.close()


def test_quiet_renews_only_owned_lease_once_per_silent_stretch(radio):
    service, scanner = radio.service, radio.scanner
    assert scanner.scan() == []
    initial = len(service.events("start"))
    radio.now[0] = 59.9
    scanner.scan()
    assert len(service.events("start")) == initial
    radio.now[0] = 60
    scanner.scan()
    assert len(service.events("start")) == initial + 1
    assert service.external == {ADAPTER}
    assert radio.session().health.status()["restarts"] == 1
    for stamp in (61, 360, 1000, 86400):
        radio.now[0] = stamp
        scanner.scan()
    assert len(service.events("start")) == initial + 1
    assert not service.events("power")


def test_cached_snapshot_is_not_reception_but_changed_metadata_is(radio):
    service, scanner = radio.service, radio.scanner
    path = service.device()
    scanner.scan()
    radio.now[0] = 50
    scanner.scan()
    assert radio.session().health.status()["quiet_seconds"] == 50
    service.devices[path]["ManufacturerData"][65534] = b"new metadata, same RSSI"
    scanner.scan()
    assert radio.session().health.status()["quiet_seconds"] == 0
    radio.now[0] = 109.9
    scanner.scan()
    assert radio.session().health.status()["restarts"] == 0
    radio.now[0] = 110
    scanner.scan()
    assert radio.session().health.status()["restarts"] == 1
    assert len(radio.session()._observations) == 1


def test_freshness_rearms_quiet_but_preserves_cooldown_and_session_budget(radio):
    service, scanner = radio.service, radio.scanner
    path = service.device()
    scanner.scan()
    for attempt, stamp in enumerate((60, 360, 660), 1):
        radio.now[0] = stamp
        scanner.scan()
        assert radio.session().health.status()["restarts"] == attempt
        radio.now[0] += 1
        service.devices[path]["RSSI"] -= 1
        scanner.scan()
        radio.now[0] += 60
        scanner.scan()
        assert radio.session().health.status()["restarts"] == attempt
    radio.now[0] = 10000
    scanner.scan()
    assert radio.session().health.status()["state"] == "limited"


def test_failed_renewal_counts_once_and_connection_retry_has_backoff(radio):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    radio.now[0] = 60
    service.start_error = "org.bluez.Error.NotReady"
    with pytest.raises(ScanUnavailable):
        scanner.scan()
    assert radio.session().health.status()["failed_restarts"] == 1
    started = len(service.events("start"))
    for stamp in (60.1, 61, 64.9):
        radio.now[0] = stamp
        with pytest.raises(ScanUnavailable):
            scanner.scan()
    assert len(service.events("start")) == started
    service.start_error = None
    radio.now[0] = 65
    scanner.scan()
    assert radio.session().health.status()["restarts"] == 1
    assert radio.session().health.status()["failed_restarts"] == 1


def test_powered_off_controller_is_not_turned_back_on_during_recovery(radio):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    service.adapters[ADAPTER]["Powered"] = False
    radio.now[0] = 60
    with pytest.raises(ScanUnavailable, match="switched off"):
        scanner.scan()
    radio.now[0] += 6
    with pytest.raises(ScanUnavailable, match="switched off"):
        scanner.scan()
    assert service.events("power") == []


def test_replacement_during_renewal_is_not_stopped_or_restarted(radio):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    old_starts = len(service.events("start"))

    def replace(proxy):
        service.adapters[ADAPTER]["Address"] = "02:00:00:00:00:99"

    service.on_properties = replace
    radio.now[0] = 60
    with pytest.raises(ScanUnavailable, match="radio changed"):
        scanner.scan()
    assert not service.events("stop")
    assert len(service.events("start")) == old_starts
    assert all(not bus.sessions for bus in service.buses)


def test_close_while_snapshot_is_blocked_does_not_revive_discovery(radio):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    entered, released = Event(), Event()
    errors = []

    def block():
        entered.set()
        assert released.wait(3)

    def work():
        try:
            scanner.scan()
        except Exception as exc:
            errors.append(exc)

    service.on_snapshot = block
    worker = Thread(target=work)
    worker.start()
    try:
        assert entered.wait(3)
        scanner.close()
    finally:
        released.set()
        worker.join(3)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], ScanUnavailable)
    assert not scanner.started
    assert all(bus.closed for bus in service.buses)


@pytest.mark.parametrize("stage", ["stop", "start", "properties"])
def test_close_during_renewal_does_not_commit_a_late_session(radio, stage):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    setattr(service, "on_" + stage, lambda proxy: scanner.close())
    radio.now[0] = 60
    with pytest.raises(ScanUnavailable, match="stopped"):
        scanner.scan()
    assert not scanner.started
    assert all(bus.closed and not bus.sessions for bus in service.buses)


def test_inactive_scanner_does_not_issue_recovery_calls(radio):
    service, scanner = radio.service, radio.scanner
    scanner.scan()
    calls = list(service.calls)
    radio.now[0], radio.active[0] = 60, False
    with pytest.raises(ScanUnavailable, match="stopped"):
        scanner.scan()
    assert service.calls == calls


def test_inprogress_is_a_refused_lease_and_releases_failed_private_bus(radio):
    service, scanner = radio.service, radio.scanner
    service.start_error = "org.bluez.Error.InProgress"
    with pytest.raises(ScanUnavailable, match="InProgress"):
        scanner.scan()
    assert all(not bus.sessions for bus in service.buses)
    scanner.close()
    assert all(bus.closed for bus in service.buses)


def test_service_exception_releases_snapshots_and_connections(radio):
    service, scanner = radio.service, radio.scanner
    service.device()
    scanner.scan()
    service.snapshot_error = "org.freedesktop.DBus.Error.ServiceUnknown"
    with pytest.raises(ScanUnavailable, match="service stopped"):
        scanner.scan()
    gc.collect()
    assert all(ref() is None for ref in service.snapshots)
    assert all(bus.closed for bus in service.buses)


def test_no_adapter_closes_temporary_connections(radio):
    radio.service.adapters.clear()
    with pytest.raises(ScanUnavailable, match="No Bluetooth adapter"):
        radio.scanner.scan()
    assert all(bus.closed for bus in radio.service.buses)


def test_snapshots_do_not_survive_scan_or_close(radio):
    radio.service.device(data=b"x" * 100000)
    seen = radio.scanner.scan()
    assert len(seen) == 1 and seen[0]["manufacturer"][65534] == b"x" * 100000
    gc.collect()
    assert all(ref() is None for ref in radio.service.snapshots)
    session = radio.session()
    fingerprint = next(iter(session._observations.values()))
    assert len(fingerprint[1]) == 16
    radio.scanner.close()
    assert session._observations == {}
    assert all(bus.closed for bus in radio.service.buses)


def test_single_selected_adapter_never_includes_a_longer_path_prefix():
    service = BlueZ()
    service.adapters = {OTHER: {"Address": ADDRESS, "Powered": True},
                        OTHER + "0": {"Address": "02:00:00:00:00:02", "Powered": True}}
    service.device(adapter=OTHER, address="02:11:22:33:44:01")
    service.device(adapter=OTHER + "0", address="02:11:22:33:44:02")
    scanner = ble.BleScanner(dbus_module=service.module, adapter_path=OTHER)
    try:
        assert [item["address"] for item in scanner.scan()] == ["02:11:22:33:44:01"]
    finally:
        scanner.close()


def test_multiple_controllers_keep_independent_health_and_share_one_snapshot_per_poll():
    service, now = BlueZ(), [0.0]
    service.adapters[OTHER] = {"Address": "02:00:00:00:00:02", "Powered": True}
    first = service.device(rssi=-80)
    service.device(adapter=OTHER, rssi=-60)
    scanner = AllBle(dbus_module=service.module, clock=lambda: now[0])
    try:
        assert [item["rssi"] for item in scanner.scan()] == [-60]
        assert service.events("filter", ADAPTER)[0][-1] == "le"
        assert service.events("filter", OTHER)[0][-1] == "auto"
        count = len(service.snapshots)
        now[0] = 50
        service.devices[first]["ManufacturerData"][65534] = b"fresh"
        scanner.scan()
        assert len(service.snapshots) == count + 1
        now[0] = 60
        scanner.scan()
        assert scanner._sessions[ADAPTER].health.status()["restarts"] == 0
        assert scanner._sessions[OTHER].health.status()["restarts"] == 1
        assert len(service.events("start", ADAPTER)) == 1
        assert len(service.events("start", OTHER)) == 2
    finally:
        scanner.close()


def test_a_lone_adapter_takes_short_turns_at_classic_bluetooth():
    service, now = BlueZ(), [0.0]
    scanner = AllBle(dbus_module=service.module, clock=lambda: now[0])
    service.device()
    modes = []
    try:
        while now[0] < 180:
            assert len(scanner.scan()) == 1
            modes.append(service.events("filter", ADAPTER)[-1][-1])
            now[0] += 1
        status = scanner.status()[0]
    finally:
        scanner.close()
    assert 0.1 < modes.count("auto") / len(modes) < 0.2
    assert modes[:45] == ["le"] * 45
    assert status["restarts"] == 0 and status["turns"]


def test_hotplug_replacement_and_first_adapter_removal_keep_correct_modes():
    service, now = BlueZ(), [0.0]
    service.adapters[OTHER] = {"Address": "02:00:00:00:00:02", "Powered": True}
    scanner = AllBle(dbus_module=service.module, clock=lambda: now[0])
    try:
        scanner.scan()
        old = scanner._sessions[ADAPTER]
        service.adapters[ADAPTER]["Address"] = "02:00:00:00:00:99"
        now[0] = 6
        scanner.scan()
        assert old is not scanner._sessions[ADAPTER]
        assert not service.events("stop", ADAPTER)
        del service.adapters[ADAPTER]
        now[0] = 12
        scanner.scan()
        assert list(scanner._sessions) == [OTHER]
        assert service.events("filter", OTHER)[-1][-1] == "le"
        assert scanner.status()[0]["classic"] is False
    finally:
        scanner.close()


@pytest.mark.parametrize("field,value", [
    ("name", "New name"), ("uuids", ["180f"]), ("manufacturer", {1: b"new"}),
    ("service_data", {"180f": b"new"}), ("raw_ad", b"new"), ("tx_power", -4),
    ("appearance", 1), ("classic", True), ("address_type", 0), ("rssi", -61),
])
def test_fingerprint_admits_new_evidence_at_same_signal_strength(field, value):
    previous, item = {}, {"address": ADDRESS, "rssi": -60}
    assert ble.fresh_observation(item, previous)
    assert not ble.fresh_observation(item, previous)
    item[field] = value
    assert ble.fresh_observation(item, previous)
    assert not ble.fresh_observation(item, previous)


def test_fingerprint_cache_is_bounded_and_metadata_order_is_stable(monkeypatch):
    monkeypatch.setattr(ble, "OBSERVATION_LIMIT", 3)
    previous = {}
    for index in range(4):
        assert ble.fresh_observation({"address": str(index), "rssi": -60}, previous)
    assert list(previous) == ["1", "2", "3"]
    item = {"address": "3", "rssi": -60, "uuids": ["b", "a"], "manufacturer": {2: b"b", 1: b"a"}}
    assert ble.fresh_observation(item, previous)
    item.update(uuids=["a", "b"], manufacturer={1: b"a", 2: b"b"})
    assert not ble.fresh_observation(item, previous)


@pytest.mark.parametrize("fail", [False, True])
def test_recon_releases_snapshot_and_last_record_before_idle_or_retry(fail):
    class Batch(list):
        pass

    class Record(dict):
        pass

    refs = []

    def scan():
        item = Record(address=ADDRESS, rssi=-60)
        batch = Batch([item])
        refs.extend([weakref.ref(batch), weakref.ref(item)])
        return batch

    class Stop:
        stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, pause):
            gc.collect()
            assert all(ref() is None for ref in refs)
            assert pause == 5 if fail else 0 < pause <= recon_engine.BLE_INTERVAL
            self.stopped = True

    def observe(*args):
        if fail:
            raise RuntimeError("synthetic observer failure")

    subject = SimpleNamespace(ble=SimpleNamespace(scan=scan), errors={}, _stop=Stop(), _observe=observe)
    recon_engine.Recon._ble_loop(subject)


def test_poll_delay_compensates_processing_and_keeps_idle_time():
    assert ble.poll_delay(1, 0, 0.7) == pytest.approx(0.3)
    assert ble.poll_delay(1, 0, 2) == 0.05
    assert ble.poll_delay(0.01, 0, 2) == 0.01


def test_wardrive_forwards_changed_metadata_to_alerts_at_unchanged_rssi():
    offered = []
    subject = SimpleNamespace(watch=SimpleNamespace(offer_ble=offered.append), log_without_fix="off")
    previous = {}
    item = {"address": ADDRESS, "rssi": -60, "manufacturer": {1: b"initial"}}
    for record in (item, dict(item), dict(item, manufacturer={1: b"updated"})):
        engine.Wardrive._ble_seen(subject, record, previous, 0, None, True, -100, True)
    assert [item["manufacturer"][1] for item in offered] == [b"initial", b"updated"]
    subject._storage_paused = True
    paused = dict(item, manufacturer={1: b"after storage resumed"})
    engine.Wardrive._ble_seen(subject, paused, previous, 0, None, True, -100, True)
    assert len(offered) == 3  # Alert classification continues while observation storage is paused.
    subject._storage_paused = False
    engine.Wardrive._ble_seen(subject, paused, previous, 0, None, True, -100, True)
    assert len(offered) == 3


def test_multiple_controller_error_does_not_discard_healthy_results():
    service = BlueZ()
    service.adapters[OTHER] = {"Address": "02:00:00:00:00:02", "Powered": True}
    service.device()

    def refuse(proxy):
        if proxy.path == OTHER:
            raise DBusException("org.bluez.Error.NotReady")

    service.on_start = refuse
    scanner = AllBle(dbus_module=service.module)
    try:
        assert len(scanner.scan()) == 1
        status = {item["name"]: item for item in scanner.status()}
        assert status["hci0"]["discovering"] is True
        assert status["hci1"]["discovering"] is False
        assert "not ready" in status["hci1"]["error"]
    finally:
        scanner.close()


def test_replacing_controller_preserves_budget_and_cooldown():
    service, now = BlueZ(), [0.0]
    scanner = AllBle(dbus_module=service.module, clock=lambda: now[0])
    try:
        scanner.scan()
        now[0] = 60
        scanner.scan()
        assert scanner._sessions[ADAPTER].health.status()["restarts"] == 1
        service.adapters[ADAPTER]["Address"] = "02:00:00:00:00:99"
        now[0] = 66
        scanner.scan()
        assert scanner._sessions[ADAPTER].health.status()["restarts"] == 1
        now[0] = 126
        scanner.scan()
        assert scanner._sessions[ADAPTER].health.status()["restarts"] == 1
        now[0] = 360
        scanner.scan()
        assert scanner._sessions[ADAPTER].health.status()["restarts"] == 2
    finally:
        scanner.close()


def test_close_during_adapter_reordering_does_not_revive_or_commit_status():
    service, now = BlueZ(), [0.0]
    service.adapters[OTHER] = {"Address": "02:00:00:00:00:02", "Powered": True}
    scanner = AllBle(dbus_module=service.module, clock=lambda: now[0])
    scanner.scan()
    del service.adapters[ADAPTER]
    service.on_stop = lambda proxy: scanner.close()
    now[0] = 6
    with pytest.raises(ScanUnavailable, match="stopped"):
        scanner.scan()
    assert scanner.status() == []
    assert not scanner.started and all(bus.closed for bus in service.buses)


def test_close_during_record_conversion_does_not_refill_fingerprint_cache(radio, monkeypatch):
    radio.service.device()
    radio.scanner.scan()
    session = radio.session()
    record = session._record

    def closing_record(device):
        radio.scanner.close()
        return record(device)

    monkeypatch.setattr(session, "_record", closing_record)
    with pytest.raises(ScanUnavailable, match="stopped"):
        radio.scanner.scan()
    assert session._observations == {}


def test_binding_an_owner_stop_event_updates_existing_session_health(radio):
    radio.scanner.scan()
    stopped = Event()
    radio.scanner.set_active(lambda: not stopped.is_set())
    stopped.set()
    radio.now[0] = 60
    assert radio.session().health.status()["state"] == "stopped"
    with pytest.raises(ScanUnavailable, match="stopped"):
        radio.scanner.scan()


def test_stopped_discovery_does_not_restart_on_every_poll(radio):
    radio.scanner.scan()
    radio.service.force_stopped.add(ADAPTER)
    radio.now[0] = 5
    radio.scanner.scan()
    started = len(radio.service.events("start"))
    for stamp in (5.1, 6, 9.9):
        radio.now[0] = stamp
        radio.scanner.scan()
    assert len(radio.service.events("start")) == started
    radio.now[0] = 10
    radio.scanner.scan()
    assert len(radio.service.events("start")) == started + 1
