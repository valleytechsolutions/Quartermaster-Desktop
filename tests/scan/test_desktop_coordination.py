"""Exercise Desktop boundaries using simulated radios, with no host radio changes."""
import importlib.util
import os
from pathlib import Path
import sys
import subprocess
import threading
import time
from types import SimpleNamespace

from quartermaster import hardware, scan_coordinator as sc
from quartermaster.radio import wifi
from tests.scan.test_shared_scan import radio


class Recovery:
    status = "clear"

    def __init__(self, **kwargs):
        self.closed = False

    def blocked(self, adapter):
        return adapter.get("restore_pending", False)

    def close(self):
        self.closed = True


class Controller:
    def __init__(self, cfg, logs, **options):
        self.cfg, self.options = cfg, options
        self.sources = self.reserved = []
        self.closed = threading.Event()

    def attach(self, adapters):
        self.sources = list(adapters)
        return list(adapters)

    def reserve(self, adapters):
        self.reserved = list(adapters)

    @property
    def status(self):
        return {"state": "active", "assignments": [{"interface": a["interface"], "channels": len(a["freqs"]),
                "bands": a["bands"]} for a in self.sources]}

    def close(self):
        self.closed.set()


def test_stop_is_prompt_fences_late_results_and_restores_once(tmp_path):
    entered, release, closed = threading.Event(), threading.Event(), []

    class Blocking:
        def __init__(self, adapter):
            self.adapter, self.interface = adapter, adapter["interface"]
            self.halt = threading.Event()

        def scan(self):
            entered.set()
            assert release.wait(4)
            return [{"bssid": "00:11:22:33:44:55"}]

        def close(self):
            closed.append(self.interface)

    heard = []
    fleet = sc.Fleet([radio(1)], lambda *args: heard.append(args), 0,
        cfg={"adaptive_wardriving": True}, logs=tmp_path, scanner=Blocking, controller=Controller, recovery=Recovery)
    try:
        fleet.start()
        assert entered.wait(2)
        assert fleet.coordinator.cfg["wifi_channel_priority"] == "popular"
        assert fleet.coordinator.reserved == fleet.coordinator.sources
        began = time.monotonic()
        fleet.stop()
        fleet.stop()
        assert time.monotonic() - began < .5
        fleet.refresh([radio(2)])
        assert not fleet.running
        assert fleet.coordinator.options["stopping"]()
    finally:
        release.set()
        fleet.stop()
        fleet._cleanup.join(3)
    assert not fleet._cleanup.is_alive()
    assert heard == [] and closed == ["wlan1"]
    assert fleet.coordinator.closed.is_set() and fleet.recovery.closed


def test_recovery_blocks_only_affected_radio_before_start(tmp_path):
    fleet = sc.Fleet([], lambda *_: None, 0, cfg={}, logs=tmp_path, controller=Controller, recovery=Recovery)
    fleet.recovery.status = "pending"
    # Avoid starting threads here; the hook receives exactly what would scan.
    attached = []
    original = wifi.WifiFleet.refresh
    try:
        wifi.WifiFleet.refresh = lambda self, adapters: attached.extend(adapters)
        fleet.refresh([dict(radio(1), restore_pending=True), radio(2)])
        assert [a["interface"] for a in attached] == ["wlan2"]
        assert fleet.coordination_status()["recovery_blocked"] == ["wlan1"]
        assert fleet.coordination_status()["state"] == "restore-pending"
    finally:
        wifi.WifiFleet.refresh = original
        fleet.stop()
        fleet._cleanup.join(3)


def test_reused_interface_discards_old_results_before_new_worker_runs():
    entered, release, delivered = threading.Event(), threading.Event(), threading.Event()
    heard, instances = [], []

    class Reader:
        def __init__(self, adapter):
            self.adapter, self.interface, self.halt = adapter, adapter["interface"], threading.Event()
            instances.append(self)

        def scan(self):
            if self.adapter["ifindex"] != 999:
                entered.set()
                assert release.wait(3)
            else:
                self.halt.wait(.01)
            return [self.adapter["ifindex"]]

    def sink(values, adapter):
        heard.extend(values)
        delivered.set()

    fleet = wifi.WifiFleet([radio(1)], sink, scanner=Reader)
    try:
        fleet.start()
        assert entered.wait(2)
        fleet.refresh([dict(radio(1), ifindex=999)])
        assert instances[0].halt.is_set()
        release.set()
        assert delivered.wait(2)
    finally:
        release.set()
        fleet.stop()
    assert len(instances) == 2 and heard and set(heard) == {999}


def test_helper_execution_budget_waits_without_starting_extra_scans(monkeypatch):
    lock, release = threading.Lock(), threading.Event()
    active, peak, entered = [0], [0], threading.Event()

    def scan(self):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            if active[0] == 4:
                entered.set()
        try:
            assert release.wait(3)
            return []
        finally:
            with lock:
                active[0] -= 1

    monkeypatch.setattr(wifi.AdapterScanner, "scan", scan)
    slots = threading.BoundedSemaphore(4)
    scanners = [sc.Scanner(radio(i), slots=slots) for i in range(1, 9)]
    workers = [threading.Thread(target=reader.scan) for reader in scanners]
    try:
        for worker in workers:
            worker.start()
        assert entered.wait(2)
        assert active[0] == 4
        for reader in scanners[4:]:
            reader.halt.set()
    finally:
        release.set()
        for worker in workers:
            worker.join(3)
    assert peak[0] == 4 and all(not worker.is_alive() for worker in workers)


def test_backend_selection_preserves_windows_and_explicit_monitor_settings(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(sc, "Fleet", lambda *args, **kwargs: made.append(kwargs) or "shared")
    monkeypatch.setattr(sc, "os", SimpleNamespace(name="posix"))
    args = (sc.LegacyFleet, [], lambda *_: None, 0)
    assert sc.create(*args, cfg={}, logs=tmp_path) == "shared"
    for cfg in ({"deep_scan": True}, {"direct_scan": True}):
        assert isinstance(sc.create(*args, cfg=cfg, logs=tmp_path), sc.LegacyFleet)
    monkeypatch.setattr(sc, "os", SimpleNamespace(name="nt"))
    assert isinstance(sc.create(*args, cfg={}, logs=tmp_path), sc.LegacyFleet)
    assert len(made) == 1


def test_discovery_only_assigns_enabled_frequencies_and_stable_physical_ids(tmp_path):
    info = hardware.parse_iw_phy("""Band 1:
        * 2412 MHz [1]
        * 2437 MHz [6] (disabled)
        * 5180 MHz [36]
        * 5955 MHz [1] (disabled)
        * 100 MHz [1]
""")
    assert info["freqs"] == [2412, 5180]
    assert info["bands"] == ["2.4", "5"] and info["six_off"]
    assert hardware.radio_identity("wifi", tmp_path / "a", permanent_mac="02:11:22:33:44:55") == \
        hardware.radio_identity("wifi", tmp_path / "b", permanent_mac="02:11:22:33:44:55")


def test_helper_has_room_for_multiple_lease_owners_and_status_queries(monkeypatch):
    # Only session bookkeeping is exercised. No Linux system operation runs.
    if os.name == "nt":
        for name in ("fcntl", "grp", "pwd"):
            monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    path = Path(__file__).resolve().parents[2] / "engine" / "packaging" / "radiod.py"
    spec = importlib.util.spec_from_file_location("scan_test_radiod", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    helper = module.Helper(system=SimpleNamespace())
    sessions = [helper.open_session(lambda *_: None, uid=1000) for _ in range(7)]
    assert all(sessions)
    while len(helper.sessions) < module.MAX_CLIENTS:
        assert helper.open_session(lambda *_: None, uid=1000) is not None
    assert helper.open_session(lambda *_: None, uid=1000) is None
    country, commands = ["00"], []

    def run(*args):
        commands.append(args)
        country[0] = args[-1]
        return 0, "", ""

    helper.system.regdom, helper.system.run = lambda: country[0], run
    result = sessions[0].handle(b'{"cmd":"set_country","country":"US"}')
    assert result["ok"] and result["changed"] and country[0] == "US"
    result = sessions[0].handle(b'{"cmd":"set_country","country":"GB"}')
    assert result["ok"] and not result["changed"] and country[0] == "US"
    assert len(commands) == 1
    assert not sessions[0].handle(b'{"cmd":"set_country","country":"../x"}')["ok"]


def test_isolated_guard_worker_can_import_vendored_recovery_code(tmp_path):
    from quartermaster.radio import autoconnect
    code = "import runpy,sys; runpy.run_path(sys.argv[1], run_name='__main__'); import quartermaster.radio.managed_scan"
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code, autoconnect.__file__],
                            cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_shared_tuning_uses_one_owner_and_obeys_power_guard(monkeypatch):
    from quartermaster.engine import Wardrive
    from quartermaster.recon_engine import Recon
    monkeypatch.setattr(sc, "os", SimpleNamespace(name="posix"))
    owner = SimpleNamespace(deep=None, fleet_class=sc.LegacyFleet,
                            cfg={"radio_tuning": True, "adaptive_wardriving": True})
    adapters = [radio(1), radio(2)]
    assert Wardrive._deep_scan(owner, adapters) is adapters
    assert Recon._deep_scan(owner, adapters) is adapters
    assert owner.deep is None
    checked, eased = [], []
    guard = SimpleNamespace(check=lambda *args: checked.append(args) or [("untune", "wlan2")],
                            forget=lambda: [], stuck=False)
    shared = SimpleNamespace(tuning_status=lambda: {"wlan2": {"state": "applied"}},
                             ease_tuning=lambda name: eased.append(name))
    owner.guard, owner.fleet = guard, SimpleNamespace(coordinator=shared)
    owner._scanning, owner._node_bands = adapters, lambda: ()
    Wardrive._guard_power(owner)
    assert checked[0][2] == ["wlan2"] and eased == ["wlan2"]
