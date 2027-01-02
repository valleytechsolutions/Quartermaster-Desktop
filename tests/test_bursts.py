"""Scanning in bursts: the helper's part, one radio's part, and the fleet that draws channels from one pool."""

import errno
import os
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from quartermaster import bursts, deepscan, engine, radio_helper, scan_coordinator, wifi
from quartermaster.radio import nl80211
from scan.radiod_fixture import radiod

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Linux Wi-Fi control")
G2 = [2412, 2437, 2462]
G5 = [5180, 5200, 5745]
SIX = [5975, 6055, 6135]


class Air:
    """What Linux would answer: channels, scans that end at once, and the networks on each channel."""

    def __init__(self, six=True, country="US"):
        self.six, self.code = six, country
        self.nets, self.now = {}, 100.0
        self.events = {}
        self.visits, self.errors, self.reads = [], {}, 0
        self.lock = threading.Lock()

    def channels(self, link, wiphy=None):
        rows = {f: {"passive": False, "off": False} for f in G2 + G5}
        rows.update({f: {"passive": True, "off": not (self.six and self.code == "US")} for f in SIX})
        rows[2484] = {"passive": True, "off": True}
        return {wiphy: rows}

    def country(self, link, wiphy=None):
        return self.code

    def heard(self, link, index, since, now=None):
        self.reads += 1
        found = [dict(n, last_seen_ms=int((self.now - n["heard_at"]) * 1000), near=set(n.get("near", ())))
                 for n in self.nets.values() if n["heard_at"] >= since]
        return found, set()


def network(bssid, freq, at=0.0, **more):
    return dict({"bssid": bssid, "frequency": freq, "ssid": "x", "hidden": False, "wps": False, "wpa": None,
                 "rsn": None, "rssi": -50.0, "privacy": False, "ibss": False, "heard_at": at, "ds": None}, **more)


class Link:
    def __init__(self, air, groups=()):
        self.air, self.queue = air, []
        if groups:
            air.events[len(air.events)] = self

    def events(self, seconds):
        batch, self.queue = self.queue, []
        return batch

    def close(self):
        pass


class Start:
    external_only = False

    def __init__(self, air):
        self.air, self.asked, self.reply, self.ended = air, [], 0, nl80211.RESULTS

    def start(self, interface, index, freqs, passive, take):
        self.asked.append((interface, tuple(freqs), passive, take))
        code = self.air.errors.get(interface, self.reply)
        if callable(code):
            code = code(freqs)
        if not code or code == errno.EBUSY:
            self.air.now += .5
            for link in self.air.events.values():
                link.queue.append((self.ended, index))
            for net in self.air.nets.values():
                if net["frequency"] in freqs or code:      # the other program sweeps every channel
                    net["heard_at"] = self.air.now - .1
        return code

    def country(self, code):
        self.air.code = code
        return True


@pytest.fixture
def air(monkeypatch, tmp_path):
    air = Air()
    for name in ("channels", "country", "heard"):
        monkeypatch.setattr(nl80211, name, getattr(air, name))
    monkeypatch.setattr(bursts.time, "sleep", lambda s: None)
    for index, name in enumerate(("wlan0", "wlan1", "wlan2")):
        base = tmp_path / name
        (base / "phy80211").mkdir(parents=True)
        (base / "ifindex").write_text(str(index + 3))
        (base / "operstate").write_text("down")
        (base / "phy80211" / "index").write_text(str(index))
    air.sys = tmp_path
    return air


def radio(air, name="wlan0", pool=None, make=bursts.BurstScanner, **adapter):
    pool = pool or bursts.Pool(Start(air), "US", clock=lambda: air.now)
    return make(dict({"interface": name, "external": True, "bands": []}, **adapter), pool,
                               netlink=lambda groups=(): Link(air, groups), clock=lambda: air.now,
                               boottime=lambda: air.now, sys_net=str(air.sys))


def test_bursts_reach_every_band_and_report_each_sighting_once(air):
    air.nets = {1: network("02:00:00:00:00:01", 2437), 2: network("02:00:00:00:00:02", 5180),
                3: network("02:00:00:00:00:03", 6055)}
    one = radio(air)
    got = [n for _ in range(12) for n in one.scan()]
    assert {n["band"] for n in got} == {"2.4", "5", "6"}
    assert one.adapter["bands"] == ["2.4", "5", "6"]
    visits = {f: sum(f in asked[1] for asked in one.pool.start.asked) for f in G2 + G5 + SIX}
    assert min(visits.values()) >= 1 and 2484 not in {f for a in one.pool.start.asked for f in a[1]}
    for net in got:
        assert net["lag"] >= 0 and net["capabilities"] and net["interface"] == "wlan0" and "near" not in net
    assert sum(n["frequency"] == 2437 for n in got) == visits[2437]
    assert one.sweeps == 12 and one.method == "burst"


def test_passive_channels_are_only_listened_to(air):
    one = radio(air)
    for _ in range(12):
        one.scan()
    for _, freqs, passive, _ in one.pool.start.asked:
        assert passive == (freqs[0] in SIX)


def test_6_ghz_comes_on_when_linux_has_no_country_yet(air):
    air.code = "00"
    one = radio(air)
    one.scan()
    assert air.code == "US"
    for _ in range(8):
        one.scan()
    assert any(f in SIX for a in one.pool.start.asked for f in a[1])


def test_a_country_somebody_chose_is_left_alone(air):
    air.code = "DE"
    radio(air).scan()
    assert air.code == "DE"


def test_the_country_of_the_drive_comes_back_when_linux_drops_it(air):
    """Losing the network that announced your country puts back the adapter maker's, which may have no 6 GHz."""
    one = radio(air)
    one.scan()
    air.code = "GB"
    air.now += 20
    one.scan()
    assert air.code == "US"
    air.code = "GB"                        # a system that insists is asked again every 15 s, not at every scan
    one.scan()
    assert air.code == "GB"


def test_a_country_picked_in_settings_wins_over_the_systems(air):
    air.code = "DE"
    radio(air, pool=bursts.Pool(Start(air), "US", clock=lambda: air.now, picked=True)).scan()
    assert air.code == "US"


def test_a_country_change_is_noticed_at_once(air):
    air.six = False
    one = radio(air)
    one.scan()
    assert one.adapter["bands"] == ["2.4", "5"]
    air.six = True
    one.events.queue.append((nl80211.REG_CHANGE, None))
    one.scan()
    assert one.adapter["bands"] == ["2.4", "5", "6"]


def test_another_programs_scan_is_used_not_an_error(air):
    air.nets = {1: network("02:00:00:00:00:01", 2437)}
    one = radio(air)
    one.scan()
    one.pool.start.reply = errno.EBUSY
    got = [n for _ in range(6) for n in one.scan()]
    assert got and not one.last_error and one.method == "shared"
    assert one.pool.conductor.status(air.now)["radios"]["wlan0"]["waiting"] == []


def test_a_refused_channel_never_stops_the_adapter(air):
    one = radio(air)
    one.pool.start.reply = lambda freqs: errno.EINVAL if 5745 in freqs else 0
    for _ in range(40):
        one.scan()
    done = {f for a in one.pool.start.asked if 5745 not in a[1] for f in a[1]}
    assert done == set(G2 + G5 + SIX) - {5745}


def test_a_radio_that_is_off_gives_its_channels_to_the_others(air):
    pool = bursts.Pool(Start(air), "US", clock=lambda: air.now)
    one, two = radio(air, "wlan0", pool), radio(air, "wlan1", pool)
    one.scan()
    air.errors["wlan1"] = errno.ENETDOWN
    with pytest.raises(wifi.ScanUnavailable, match="switched off"):
        two.scan()
    assert set(pool.conductor.status(air.now)["radios"]) == {"wlan0"}
    air.errors.clear()
    two.scan()
    assert set(pool.conductor.status(air.now)["radios"]) == {"wlan0", "wlan1"}


def test_the_connected_radio_rests_between_bursts_and_is_never_taken_over(air):
    (air.sys / "wlan0" / "operstate").write_text("up")
    one = radio(air)
    one.scan()
    assert one.pool.conductor.radios["wlan0"].duty == bursts.ONLINE_DUTY
    assert one.pool.start.asked[0][3] is False
    assert radio(air, "wlan1").scan() is not None


def test_the_connected_radio_does_less_while_another_can_work(air):
    (air.sys / "wlan0" / "operstate").write_text("up")
    pool = bursts.Pool(Start(air), "US", clock=lambda: air.now)
    one, two = radio(air, "wlan0", pool), radio(air, "wlan1", pool)
    one.scan()
    two.scan()
    air.now += 60
    one.scan()
    assert pool.conductor.radios["wlan0"].duty == bursts.SPARED_DUTY
    assert pool.conductor.radios["wlan1"].duty == 1.0
    two.close()
    air.now += 60
    one.scan()
    assert pool.conductor.radios["wlan0"].duty == bursts.ONLINE_DUTY


def test_a_radio_that_lost_its_connection_gets_time_to_find_it(air):
    state = air.sys / "wlan0" / "operstate"
    state.write_text("up")
    one = radio(air)
    one.scan()
    before = len(one.pool.start.asked)
    state.write_text("down")
    assert one.scan() == [] and len(one.pool.start.asked) == before
    air.now += bursts.RECONNECT + 1
    one.scan()
    assert len(one.pool.start.asked) == before + 1
    assert one.pool.conductor.radios["wlan0"].duty == 1.0


def test_a_beacon_that_names_a_6_ghz_twin_sends_a_radio_there(air):
    one = radio(air)
    for _ in range(9):
        one.scan()
    air.now += 15
    for f in G2 + G5:                      # everything else was just visited
        one.pool.conductor.channels[f].last = air.now
    for f in SIX:
        one.pool.conductor.channels[f].last = air.now - 11
    _, _, near = one.pool.fresh([network("02:00:00:00:00:09", 2437, near={(6135, "02:00:00:00:00:10")})])
    assert near == {6135: 1}
    one.pool.conductor.hint(near, air.now)
    one.scan()
    assert 6135 in one.pool.start.asked[-1][1]
    assert one.pool.fresh([network("02:00:00:00:00:09", 2437, near={(6135, "")})])[2] == {}


def test_bands_left_out_in_settings_are_not_visited(air):
    one = radio(air, pool=bursts.Pool(Start(air), "US", ("5", "6"), clock=lambda: air.now))
    for _ in range(8):
        one.scan()
    assert all(f > 5000 for a in one.pool.start.asked for f in a[1])


def test_without_permission_the_old_way_takes_over(air, monkeypatch):
    class Old:
        def __init__(self, adapter):
            pass

        def scan(self):
            return ["old"]
    monkeypatch.setattr(wifi, "AdapterScanner", Old)
    one = radio(air)
    one.pool.start.reply = errno.EPERM
    assert one.scan() == ["old"] and one.scan() == ["old"]
    assert not one.pool.conductor.radios


# The helper's part
class System:
    def __init__(self, replies=(0,), usb=True):
        self.replies, self._usb = list(replies), usb
        self.asked, self.ran = [], []

    def wireless(self):
        return ["wlan0"]

    def phy(self, iface):
        return "phy0"

    def ifindex(self, iface):
        return 7

    def usb(self, iface):
        return self._usb

    def trigger(self, index, freqs, passive, take=False):
        self.asked.append((index, tuple(freqs), passive, take))
        return self.replies.pop(0) if self.replies else 0

    def run(self, *words, **_):
        self.ran.append(words)
        return 0, "", ""


def session(system):
    helper = radiod.Helper(system=system)
    return helper, radiod.Session(helper, lambda data: None)


def ask(session, **request):
    import json
    return session.handle(json.dumps(dict(request, id=1)).encode())


def test_helper_starts_a_burst_on_usb_and_built_in_radios():
    for usb in (True, False):
        system = System(usb=usb)
        _, s = session(system)
        assert ask(s, cmd="burst", iface="wlan0", freqs=[2412, 5180], take=True) == {"ok": True, "errno": 0, "id": 1}
        assert system.asked == [(7, (2412, 5180), False, usb)]


@pytest.mark.parametrize("bad", [
    {"iface": "eth0"}, {"iface": "../x"}, {"freqs": []}, {"freqs": [2412, 2412]}, {"freqs": ["2412"]},
    {"freqs": [100]}, {"freqs": list(range(5000, 5065))}, {"passive": 1}, {"take": "yes"}, {"extra": 1}])
def test_helper_refuses_anything_else(bad):
    system = System()
    _, s = session(system)
    assert ask(s, **dict({"cmd": "burst", "iface": "wlan0", "freqs": [2412]}, **bad))["ok"] is False
    assert not system.asked


def test_helper_switches_a_usb_adapter_on_but_not_the_built_in_one():
    system = System([errno.ENETDOWN, 0])
    assert ask(session(system)[1], cmd="burst", iface="wlan0", freqs=[2412])["errno"] == 0
    assert system.ran == [("ip", "link", "set", "wlan0", "up")]
    system = System([errno.ENETDOWN], usb=False)
    assert ask(session(system)[1], cmd="burst", iface="wlan0", freqs=[2412])["errno"] == errno.ENETDOWN
    assert not system.ran


def test_helper_says_busy_while_the_radio_is_used_otherwise():
    system = System()
    helper, s = session(system)
    helper.scanning.add("phy0")
    assert ask(s, cmd="burst", iface="wlan0", freqs=[2412])["errno"] == errno.EBUSY
    assert not system.asked


def test_helper_ends_a_foreign_scan_only_when_asked_to(monkeypatch):
    class Nl:
        busy, log = True, []

        def trigger(self, index, freqs, passive):
            self.log.append("trigger")
            if self.busy:
                raise OSError(errno.EBUSY, "busy")

        def abort(self, index):
            self.log.append("abort")
            self.busy = False
    monkeypatch.setattr(radiod, "Nl80211", Nl)
    system = radiod.System()
    assert system.trigger(3, [2412], False) == errno.EBUSY and Nl.log == ["trigger"]
    assert system.trigger(3, [2412], False, take=True) == 0
    assert Nl.log == ["trigger", "trigger", "abort", "trigger"]


def test_helper_starter_reads_old_and_new_helpers():
    def client(*features):
        def request(cmd, **_):
            if cmd == "hello":
                return {"features": list(features)}
            raise radio_helper.HelperError(cmd + ": command failed: Device or resource busy (-16)")
        return SimpleNamespace(request=request)
    assert bursts.starter(client("burst_v1", "scan_freqs")).burst
    old = bursts.starter(client("scan_freqs"))
    assert not old.burst and old.external_only
    assert old.start("wlan0", 3, [2412], False, False) == errno.EBUSY
    assert bursts.starter(client()) is None


# The fleet and the drive
def test_only_direct_scans_on_linux_share_the_pool():
    assert bursts.wanted(wifi.WifiFleet, {"direct_scan": True})
    assert not bursts.wanted(wifi.WifiFleet, {"direct_scan": False})
    assert not bursts.wanted(object, {"direct_scan": True})


def test_fleet_gives_every_radio_its_own_channels(air, monkeypatch):
    monkeypatch.setattr(bursts.nl80211, "Netlink", lambda groups=(): Link(air, groups))
    pool = bursts.Pool(Start(air), "US")
    made = []

    def scanner(adapter, shared):
        made.append(radio(air, adapter["interface"], shared))
        return made[-1]
    monkeypatch.setattr(bursts, "BurstScanner", scanner)
    fleet = wifi.WifiFleet([{"interface": "wlan0"}, {"interface": "wlan1", "external": True}], lambda *_: None)
    fleet.pool = pool
    fleet.start()
    until = time.monotonic() + 5
    while time.monotonic() < until and not (len(made) == 2 and all(m.sweeps > 3 for m in made)):
        threading.Event().wait(.01)
    status = scan_coordinator.status(fleet, {"direct_scan": True})
    fleet.stop()
    assert all(m.sweeps > 3 for m in made)
    assert status["state"] == "pooled" and set(status["radios"]) == {"wlan0", "wlan1"}
    until = time.monotonic() + 3
    while pool.conductor.radios and time.monotonic() < until:
        threading.Event().wait(.01)
    assert not pool.conductor.radios, "a stopped radio leaves the pool"


def usb(name, bands=("2.4", "5", "6"), **more):
    return dict({"interface": name, "external": True, "monitor": True, "driver": "mt7921u",
                 "bands": list(bands)}, **more)


INSIDE = {"interface": "wlan0", "bands": ["2.4", "5"]}


class Helper:
    """The radio helper's side of monitor mode: who listens, and the channels each was given."""
    closed = None

    def __init__(self, freqs=(*G2, *G5, *SIX), **states):
        self.freqs, self.states, self.plans, self.monitors = list(freqs), states, {}, {}

    def request(self, command, iface=None, vif=None, plan=None, **_):
        if command == "adapters":
            return {"adapters": [dict({"interface": name, "freqs": self.freqs}, **state)
                                 for name, state in self.states.items()]}
        if command == "monitor_start":
            vif = "qmmon%d" % len(self.monitors)
            self.monitors[vif] = iface
            return {"vif": vif}
        if command == "monitor_stop":
            self.monitors.pop(vif, None)
        if command == "hop_plan":
            self.plans.setdefault(vif, []).append([step[0] for step in plan])
        return {}

    def close(self):
        pass


def deep(choice="auto", helper=None, **more):
    pipes = SimpleNamespace(send_bytes=lambda _: None), SimpleNamespace(poll=lambda s: time.sleep(.01)), None
    made = deepscan.DeepScan(dict({"deep_scan": True, "direct_scan": True, "deep_scan_adapter": choice,
                                   "country": "US"}, **more), process=lambda *_: pipes)
    made.client, made.sharing, made.timers = helper or Helper(), True, False
    return made


@pytest.mark.parametrize("adapters, listens", [
    ([usb("wlan1")], []),
    ([INSIDE, usb("wlan1")], []),
    ([usb("wlan1"), usb("wlan2", ("2.4", "5"))], []),
    ([usb("wlan1"), usb("wlan2")], ["wlan1"]),
    ([INSIDE, usb("wlan1"), usb("wlan2", ("2.4", "5"))], ["wlan2"]),
    ([usb("wlan1", ("2.4", "5")), usb("wlan2"), usb("wlan3")], ["6"]),
    ([usb("wlan%d" % n) for n in range(6)], ["6", "6"])])
def test_auto_takes_a_spare_adapter_and_one_with_6_ghz_when_there_are_two(adapters, listens):
    made = deep()
    managed = made.plan_roles(adapters)
    monitors = made.roles["monitors"]
    assert len(monitors) == len(listens) and len(managed) == len(adapters) - len(listens)
    if listens and listens[0] == "6":
        assert all("6" in a["bands"] for a in monitors)
    elif len(adapters) == 3:
        assert [a["interface"] for a in monitors] == listens
    assert not any("6" in a["bands"] for a in adapters) or any("6" in a["bands"] for a in managed)
    assert deepscan.preview({"direct_scan": True}, adapters)["monitors"] == monitors


@pytest.mark.parametrize("adapters", [[INSIDE, usb("wlan1")], [usb("wlan1")], [usb("wlan1"), usb("wlan2")],
                                      [INSIDE, usb("wlan1"), usb("wlan2", ("2.4", "5"))]])
def test_the_adapter_picked_in_settings_always_listens(adapters):
    made = deep("wlan1")
    assert [a["interface"] for a in made.plan_roles(adapters)] == \
        [a["interface"] for a in adapters if a["interface"] != "wlan1"]
    assert [a["interface"] for a in made.roles["monitors"]] == ["wlan1"] and "wlan1" not in made.roles["reasons"]


@pytest.mark.parametrize("adapter, state, why", [
    (usb("wlan1", monitor=False), {}, "No monitor mode"), (usb("wlan1", external=False), {}, "Built-in"),
    (usb("wlan1"), {"connected": True}, "Connected"), (usb("wlan9"), {}, "Not plugged in")])
def test_a_picked_adapter_that_cannot_listen_says_why_and_scans(adapter, state, why):
    made = deep("wlan1", Helper(wlan1=state))
    assert made.plan_roles([adapter]) == [adapter]
    assert why in made.roles["unavailable"] and made.roles["monitor"] is None


def test_a_picked_adapter_listens_again_when_it_comes_back():
    helper = Helper(wlan1={})
    made, mine, now = deep("wlan1", helper), usb("wlan1"), [0.0]
    made.clock = lambda: now[0]
    made.plan_roles([INSIDE, mine])
    assert made.start(lambda *_: None)
    try:
        listening = {"interface": "qmmon0", "type": "803"}
        assert made.follow([INSIDE], [INSIDE, listening]) == [INSIDE] and helper.monitors == {"qmmon0": "wlan1"}
        made.follow([INSIDE], [INSIDE])                         # pulled out
        assert not made.listeners
        for _ in range(3):
            now[0] += deepscan.STAGGER
            seen = [INSIDE, *(dict(listening, interface=vif) for vif in helper.monitors)] if helper.monitors else \
                [INSIDE, mine]
            scanning = made.follow([a for a in seen if a.get("type") != "803"], seen)
        assert list(helper.monitors.values()) == ["wlan1"] and scanning == [INSIDE]
        made.cap = 0                                           # the CPU cannot keep up: it scans like the others
        made.release("Busy CPU")
        assert [a["interface"] for a in made.follow([INSIDE, mine], [INSIDE, mine])] == ["wlan0", "wlan1"]
    finally:
        made.stop()


def test_a_monitor_goes_through_every_channel():
    every = [2407 + 5 * c for c in range(1, 12)] + [5000 + 5 * c for c in deepscan.planner.GHZ5 if c <= 165] + \
        [5950 + 5 * c for c in range(1, 234, 4)]
    plan = deepscan.HopPlan("US", "balanced", every)
    plan.rates5 = {36: 50.0, 40: 50.0, 44: 50.0, 48: 50.0, 149: 50.0, 153: 50.0, 157: 50.0}       # busy ones do not
    visits, seconds = set(), 0.0                                                                  # crowd out the rest
    while not set(every) <= visits and seconds < 200:
        steps = plan.build()
        assert {2412, 2437, 2462} <= {f for f, _ in steps} and plan.cycle_seconds(steps) < 7
        visits |= {f for f, _ in steps}
        seconds += plan.cycle_seconds(steps)
    assert set(every) == visits and seconds < 90
    bands = ("2.4", "5", "6")
    both = deepscan.SplitPlan("US", "balanced", [("a", bands, every), ("b", bands, every)], True)
    visits = set()
    for _ in range(8):
        built = both.build_all()
        a, b = ({f for f, _ in steps} for steps in built.values())
        assert not a & b
        visits |= a | b
    assert visits == set(every)


def test_only_access_points_nobody_has_heard_count_as_named(air):
    pool = bursts.Pool(Start(air), "US", clock=lambda: air.now)
    both = {(6135, "02:00:00:00:00:10"), (6055, "02:00:00:00:00:11"), (5975, "")}
    _, _, near = pool.fresh([network("02:00:00:00:00:10", 6135), network("02:00:00:00:00:09", 2437, near=both)])
    assert near == {6055: 1, 5975: 1}
    _, _, near = pool.fresh([network("02:00:00:00:00:09", 2437, near=both)])
    assert near == {6055: 1}, "one still to be found is looked for again, one without an address only once"


def test_the_speed_sets_the_pace(air):
    speeds = [None, 30.0, 0.0]
    pool = bursts.Pool(Start(air), "US", clock=lambda: air.now, speed=lambda: speeds.pop(0))
    usual = pool.conductor.stay
    for stay, moving in ((usual, False), (3.0, True), (90.0, False)):
        pool.pace()
        pool.pace()                        # looked at every two seconds, not with every scan
        assert (pool.conductor.stay, pool.moving) == (stay, moving)
        air.now += bursts.PACE_EVERY


def test_neighbour_report_names_6_ghz_channels():
    body = struct.pack("<HBB", 13 << 8, 131, 37) + b"\xff" + b"\0" * 12
    assert nl80211.neighbours(body) == {(6135, "")}
    two = struct.pack("<HBB", 1 << 4 | 13 << 8, 131, 37) + b"".join(
        b"\0" + bytes((2, 0, 0, 0, 0, n)) + b"\1\2\3\4\0\0" for n in (1, 2))
    assert nl80211.neighbours(two) == {(6135, "02:00:00:00:00:01"), (6135, "02:00:00:00:00:02")}
    assert nl80211.neighbours(body[:3]) == set()
    assert nl80211.neighbours(struct.pack("<HBB", 0, 81, 6)) == set()


def test_wardrive_uses_the_helper_for_the_pool(monkeypatch):
    made = []
    monkeypatch.setattr(bursts, "pool", lambda client, cfg: made.append(client) or "pool of %s" % client)
    drive = engine.Wardrive.__new__(engine.Wardrive)
    drive.cfg, drive.fleet_class, drive.deep_class = {"direct_scan": True}, wifi.WifiFleet, None
    assert drive._deep_scan([1]) == [1] and drive.pool == "pool of None"
    drive.cfg = {"direct_scan": False, "deep_scan": True}
    drive._deep_scan([1])
    assert drive.pool is None


def test_a_radio_bursts_cannot_drive_goes_on_scanning_the_old_way(air, monkeypatch):
    """Falling back must not end the radio's loop: it scans on, outside the pool, for the rest of the drive."""
    class Refuses:
        external_only = False

        def start(self, *_args):
            raise bursts.Unsupported(errno.EOPNOTSUPP, "not supported")

        def country(self, _code):
            return False
    pool, old = bursts.Pool(Refuses(), "US", clock=lambda: air.now), []
    made = []

    def scanner(adapter, shared):
        made.append(radio(air, adapter["interface"], shared))
        return made[-1]

    class Old:
        def __init__(self, adapter):
            self.adapter = adapter

        def scan(self):
            old.append(1)
            return []
    fleet = wifi.WifiFleet([{"interface": "wlan1", "external": True}], lambda *_: None)
    fleet.pool = pool
    monkeypatch.setattr(bursts, "BurstScanner", scanner)
    monkeypatch.setattr(wifi, "AdapterScanner", type("AdapterScanner", (Old,), {}))
    monkeypatch.setattr(wifi.WifiFleet, "_bursts", lambda *_: True)
    fleet.scanner_class = wifi.AdapterScanner
    fleet.start()
    until = time.monotonic() + 5
    while time.monotonic() < until and len(old) < 5:
        threading.Event().wait(.01)
    fleet.stop()
    assert len(old) >= 5 and not pool.conductor.radios and made[0].fallback is not None
