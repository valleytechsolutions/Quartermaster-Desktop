"""Several Wi-Fi adapters on Windows: what is known about each, a missing driver, and sweeps that do not start together."""
import heapq
import threading
from types import SimpleNamespace

import pytest

from quartermaster import hardware, scan_coordinator, winwifi
from quartermaster.wifi import WifiFleet

TRI_BAND = r"USB\VID_0E8D&PID_7961\000000000"
NETSH = """Interface name: Wi-Fi 2
    Number of supported bands : 3
                                2.4 GHz [ 0 MHz - 0 MHz]
                                5 GHz [ 0 MHz - 0 MHz]
                                6 GHz [ 0 MHz - 0 MHz]
"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(winwifi, "_bands", {})


def usb(part, kind="", problem=0, parent=TRI_BAND):
    return {"instance": r"USB\VID_0E8D&PID_7961&%s\6&1&0" % part, "parent": parent, "kind": kind, "problem": problem}


def test_a_usb_adapter_is_told_from_the_built_in_one_with_its_bands():
    asked = []

    def bands(name):
        asked.append(name)
        return ["2.4", "5", "6"]

    for _ in range(2):
        found = winwifi.describe("a", "MediaTek", lambda _: ("Wi-Fi 2", r"USB\VID_0E8D&PID_7961&MI_03\6&1&3"), bands)
    assert (found["external"], found["usb_id"], found["bands"]) == (True, "0e8d:7961", ["2.4", "5", "6"])
    assert asked == ["Wi-Fi 2"], "a driver's bands are asked for once"
    inside = winwifi.describe("b", "Intel", lambda _: ("Wi-Fi", r"PCI\VEN_8086&DEV_51F1\3"), lambda _: ["2.4", "5"])
    assert (inside["external"], inside["usb_id"]) == (False, "")


def test_an_unknown_answer_about_bands_is_asked_again():
    answers = [[], ["2.4"]]
    known = [winwifi.describe("a", "x", lambda _: ("Wi-Fi", ""), lambda _: answers.pop(0))["bands"] for _ in range(2)]
    assert known == [[], ["2.4"]]


def test_driver_bands_do_not_depend_on_the_language_of_windows():
    runner = lambda *a, **k: SimpleNamespace(stdout=NETSH.replace("Number of supported bands", "Unterstützte Bänder"))
    assert winwifi.driver_bands("Wi-Fi 2", runner) == ["2.4", "5", "6"]
    assert winwifi.driver_bands("", runner) == []


def test_an_adapter_without_a_driver_is_named_once_and_its_bluetooth_half_is_not_blamed():
    rows = [usb("MI_00", "Bluetooth", 10), usb("MI_03", "", 28)]
    item, = winwifi.without_interface([], rows)
    assert item["usb_id"] == "0e8d:7961" and item["port"] == TRI_BAND
    assert "Windows driver" in hardware.stall_words(hardware.explain(item))[1]
    assert winwifi.without_interface([{"usb_id": "0e8d:7961"}], rows) == []
    assert winwifi.without_interface([], [usb("MI_00", "Bluetooth", 10), usb("MI_03", "Net", 0)]) == []


def sweep(lengths, seconds=600.0):
    """Runs adapters through Turns on a simulated clock: ({name: [starts]}, {name: share of the time spent sweeping})."""
    now = [0.0]
    turns = winwifi.Turns(lambda: now[0])
    queue = [(0.0, name) for name in sorted(lengths)]
    done = dict.fromkeys(lengths, 0.0)
    starts, count = {name: [] for name in lengths}, dict.fromkeys(lengths, 0)
    while queue[0][0] < seconds:
        now[0], name = heapq.heappop(queue)
        begin = now[0] + turns.wait(name, tuple(lengths), done[name])
        done[name] = lengths[name][count[name] % len(lengths[name])]
        count[name] += 1
        starts[name].append(begin)
        heapq.heappush(queue, (begin + done[name], name))
    return starts, {n: sum(lengths[n][i % len(lengths[n])] for i in range(len(starts[n]))) / seconds for n in lengths}


@pytest.mark.parametrize("lengths", [
    {"a": [3.0], "b": [3.0]}, {"a": [4.0, 1.0], "b": [2.3]}, {"a": [3.0], "b": [3.1], "c": [2.9]},
    {"a": [4.0], "b": [4.0], "c": [4.0], "d": [4.0]}])
def test_adapters_do_not_start_together_and_stay_busy(lengths):
    starts, busy = sweep(lengths)
    gap = min(max(times) for times in lengths.values()) * winwifi.Turns.SHARE / len(lengths)
    order = sorted((at, name) for name, times in starts.items() for at in times)[len(lengths) * 2:]
    close = [b[0] - a[0] for a, b in zip(order, order[1:]) if a[1] != b[1]]
    assert close and min(close) >= gap - 1e-6
    assert min(busy.values()) > 0.8, busy


def test_one_adapter_never_waits_and_an_unplugged_one_is_forgotten():
    turns = winwifi.Turns(lambda: 10.0)
    assert [turns.wait("a", ("a",), 3.0) for _ in range(3)] == [0.0] * 3
    assert turns.wait("b", ("a", "b")) > 0
    assert turns.wait("a", ("a",), 3.0) == 0.0 and set(turns.starts) == {"a"}


def test_every_windows_adapter_scans_and_one_can_join_or_leave(monkeypatch):
    class Scanner:
        def __init__(self, adapter):
            self.adapter, self.interface = adapter, adapter["interface"]
            self.method, self.last_error, self.sweeps, self.last_sweep_seconds = "Windows WLAN", "", 0, 0.0

        def scan(self):
            self.last_sweep_seconds = 0.01
            self.sweeps += 1
            threading.Event().wait(0.01)
            return [self.interface]

    monkeypatch.setattr(winwifi, "WindowsScanner", Scanner)
    monkeypatch.setattr(winwifi.Turns, "FIRST", 0.01)
    monkeypatch.setattr(scan_coordinator, "os", SimpleNamespace(name="nt"))
    adapters = [{"interface": n, "windows": True, "external": n != "in", "bands": []} for n in ("in", "usb1", "usb2")]
    heard = {a["interface"]: threading.Event() for a in adapters}
    fleet = WifiFleet(adapters[:2], lambda nets, _: heard[nets[0]].set())
    try:
        fleet.start()
        assert heard["in"].wait(5) and heard["usb1"].wait(5)
        fleet.refresh(adapters)
        assert heard["usb2"].wait(5)
        assert "3 adapters" in scan_coordinator.status(fleet, {})["reason"]
        fleet.refresh(adapters[:1])
        assert fleet.interfaces == ("in",)
        assert "adapters" not in scan_coordinator.status(fleet, {})["reason"]
    finally:
        fleet.stop()


class Watch:
    """A Windows sweep that hears one more network every second and takes `length` seconds."""

    def __init__(self, length, now):
        self.length, self.now, self.starts, self.closed = length, now, [], False
        self.failed, self.over = False, self
        self.nets = []

    def start(self):
        self.starts.append(self.now[0])

    def wait(self, seconds):
        left = self.starts[-1] + self.length - self.now[0]
        self.now[0] += min(seconds, max(0.0, left))
        self.nets.append((winwifi.filetime() + len(self.nets), {"bssid": str(len(self.nets)), "frequency": 2412}))
        return left <= seconds

    def read(self, since):
        return [(stamp, dict(net)) for stamp, net in self.nets if stamp >= since]

    def close(self):
        self.closed = True


def test_a_long_windows_sweep_is_read_as_it_goes_and_never_cut_short():
    now = [0.0]
    watch = Watch(7.5, now)
    scanner = winwifi.WindowsScanner({"interface": "x"}, watch=lambda _: watch, clock=lambda: now[0])
    got = []
    for _ in range(8):
        got.append([n["bssid"] for n in scanner.scan()])
    assert watch.starts == [0.0] and scanner.sweeps == 1 and not scanner.sweeping
    assert scanner.last_sweep_seconds == 7.5
    assert got == [[str(n)] for n in range(8)]          # each network once, within a second of being heard
    scanner.scan()
    assert watch.starts == [0.0, 7.5]                   # the next one begins where the last one ended
    scanner.close()
    assert watch.closed


def test_a_failed_windows_sweep_starts_afresh():
    now = [0.0]
    watch = Watch(.5, now)
    watch.failed = True
    scanner = winwifi.WindowsScanner({"interface": "x"}, watch=lambda _: watch, clock=lambda: now[0])
    with pytest.raises(winwifi.ScanUnavailable):
        scanner.scan()
    assert watch.closed and not scanner.sweeping
