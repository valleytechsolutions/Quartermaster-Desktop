"""The Biscuit node and the JCMK node on the Nodes page: what starts, what waits, and what the app keeps."""

import os
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import biscuit, config, hardware, jcmk

from qmdesk import nodemode
from qmdesk.core import Controller
from qmdesk.nodemode import BISCUIT, JCMK, CountryHold, NodeModes

CORE, OTHER = "30:ed:a0:5c:41:0b", "30:ed:a0:61:7f:22"
ADAPTER = {"interface": "wlan1", "usb": True, "monitor": True, "connected": False, "default_route": False,
           "driver": "mt7921u", "freqs": [2437, 5955]}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(.005)
    assert check()


class Client:
    def __init__(self, adapters=(ADAPTER,)):
        self.adapters, self.calls = list(adapters), []
        self.closed, self.biscuit = threading.Event(), None

    def request(self, cmd, **args):
        args.pop("timeout", None)
        self.calls.append((cmd, args))
        return {"adapters": {"adapters": self.adapters}, "monitor_start": {"vif": "qmmon0"},
                "set_country": {"changed": True}}.get(cmd, {"answers": True})

    def say(self, **status):
        self.biscuit(dict(status, kind="status"))

    def sent(self, cmd):
        return [args for name, args in self.calls if name == cmd]

    def close(self):
        self.closed.set()


class Country:
    def __init__(self, calls=None):
        self.calls = calls if calls is not None else []

    def start(self):
        self.calls.append(("country", {}))

    def hold(self):
        return False


def modes(client, cfg=None, busy=lambda: "", **extra):
    extra.setdefault("country", Country())
    return NodeModes(dict(config.DEFAULTS) if cfg is None else cfg, busy, connect=lambda: (client, "ready", ""),
                     windows=False, **extra)


def test_biscuit_node_asks_for_what_quartermaster_asks_for():
    client = Client()
    m = modes(client)
    assert m.start(BISCUIT) == "" and m.running == BISCUIT
    wait_for(lambda: m.links[BISCUIT].state == biscuit.SEARCHING)
    assert client.sent("monitor_start") == [{"iface": "wlan1"}]
    assert client.sent("biscuit_node") == [{"vif": "qmmon0", "device": "pi"}]
    assert m.status(BISCUIT)["word"] == "Waiting" and m.reports_as() == "Pager:v1.1.0"
    client.say(state="scanning", name="Biscuit Pro 4C1E", heard=9, sent=7)
    s = m.status(BISCUIT)
    assert (s["word"], s["tone"], s["heard"], s["sent"]) == ("Scanning", "ok", 9, 7)
    m.stop(wait=True)
    assert client.closed.is_set() and not m.running and not m.news()


def test_the_longer_biscuit_name_is_sent_only_when_it_is_chosen():
    client = Client()
    m = modes(client, dict(config.DEFAULTS, biscuit_name="quartermaster"))
    assert m.reports_as() == "Pager:v1.1.0 QUARTERMASTER"
    m.start(BISCUIT)
    wait_for(lambda: client.sent("biscuit_node"))
    assert client.sent("biscuit_node")[0]["tag"] is True
    m.stop(wait=True)


def test_jcmk_node_lists_cores_first_and_joins_the_kept_one_later():
    client = Client()
    m = modes(client)
    m.start(JCMK)
    wait_for(lambda: m.links[JCMK].state == jcmk.PAIRING)
    assert client.sent("jcmk_node") == [{"vif": "qmmon0"}]
    client.say(state="pairing", cores=[[CORE.upper(), -48], [OTHER.upper(), None]])
    assert m.links[JCMK].cores() == [(CORE.upper(), -48), (OTHER.upper(), None)]
    assert m.pair(OTHER.upper())
    wait_for(lambda: client.sent("jcmk_pair"))
    assert client.sent("jcmk_pair") == [{"vif": "qmmon0", "core": OTHER}]
    m.stop(wait=True)
    client = Client()
    m = modes(client, dict(config.DEFAULTS, jcmk_core=CORE))
    m.start(JCMK)
    wait_for(lambda: m.links[JCMK].state == jcmk.SEARCHING)
    assert client.sent("jcmk_node") == [{"vif": "qmmon0", "core": CORE}]
    m.stop(wait=True)


def test_one_node_at_a_time_and_never_beside_a_scan_or_on_windows():
    client = Client()
    m = modes(client)
    m.start(BISCUIT)
    assert "one node mode at a time" in m.start(JCMK) and m.running == BISCUIT
    assert "Biscuit node mode is on" in m.blocks()
    m.stop(wait=True)
    assert m.blocks() == ""
    assert modes(client, busy=lambda: "Recon").start(JCMK) == "Stop Recon first: node mode scans 6 GHz only."
    windows = NodeModes(dict(config.DEFAULTS), lambda: "", connect=lambda: pytest.fail("no helper on Windows"),
                        country=Country(), windows=True)
    assert windows.start(BISCUIT) == nodemode.LINUX_ONLY and not windows.running


def test_a_node_that_stops_by_itself_is_told_once(monkeypatch):
    monkeypatch.setattr(biscuit, "ADAPTER_WAIT", 0.0)
    m = modes(Client(adapters=()))
    m.start(BISCUIT)
    wait_for(lambda: m.links[BISCUIT].state == biscuit.FAILED)
    assert m.news() == "Biscuit node: Plug in a 6 GHz USB adapter, such as an ALFA AWUS036AXM." and m.news() == ""
    assert m.status(BISCUIT)["detail"].startswith("Plug in a 6 GHz USB adapter")


def test_the_country_comes_before_the_adapter_is_looked_for():
    client = Client()
    m = modes(client, country=Country(client.calls))
    m.start(BISCUIT)
    wait_for(lambda: client.sent("biscuit_node"))
    assert [name for name, _ in client.calls[:2]] == ["country", "adapters"]
    m.stop(wait=True)


def test_a_country_linux_drops_while_a_node_runs_is_put_back():
    client, kernel = Client(), ["US"]
    cfg = dict(config.DEFAULTS, country="US", country_set=True)
    hold = CountryHold(cfg, read=lambda: kernel[0], connect=lambda: (client, "ready", ""))
    hold.start()
    client.calls.clear()
    assert not hold.hold() and not client.calls
    kernel[0] = "CN"
    assert hold.hold()
    assert client.sent("set_country") == [{"country": "US", "replace": True}]
    # Another country picked in Settings meanwhile is not taken back.
    client.calls.clear()
    cfg["country"], kernel[0] = "CA", "CA"
    assert not hold.hold() and not hold.hold()
    assert client.sent("set_country") == [{"country": "CA"}]
    # The world rules are nobody's choice, so they are never put back.
    kernel[0] = "00"
    hold.start()
    client.calls.clear()
    kernel[0] = "DE"
    assert not hold.hold() and not client.calls


def test_a_running_node_has_its_country_held(monkeypatch):
    monkeypatch.setattr(nodemode, "HOLD_EVERY", 0.01)
    held = threading.Event()
    country = SimpleNamespace(start=lambda: None, hold=held.set)
    m = modes(Client(), country=country)
    m.start(BISCUIT)
    assert held.wait(5)
    m.stop(wait=True)
    wait_for(lambda: not any(t.name == "node-country" for t in threading.enumerate()))


@pytest.mark.parametrize("status,words", [
    ({"state": "scanning", "ack_support": False}, "Adapter ACK unavailable"),
    ({"state": "scanning", "last_contact_age": 12, "last_ack_age": None}, "No recent core reply"),
    ({"state": "scanning", "last_contact_age": 40, "last_ack_age": 2}, ""),
    ({"state": "searching", "last_contact_age": 40}, ""),
    ({"state": "off", "ack_support": False}, ""),
])
def test_missing_link_evidence_is_said_as_quartermaster_says_it(status, words):
    assert nodemode.link_notice(status) == words


def test_the_core_and_the_name_are_kept_and_bad_ones_are_not(tmp_path):
    path = tmp_path / "config.json"
    cfg = config.load(path)
    assert cfg["jcmk_core"] == "" and cfg["biscuit_name"] == "pager"
    cfg.update(jcmk_core=CORE, biscuit_name="quartermaster")
    config.save(cfg, path)
    assert (config.load(path)["jcmk_core"], config.load(path)["biscuit_name"]) == (CORE, "quartermaster")
    cfg.update(jcmk_core="ff:ff:ff:ff:ff:ff", biscuit_name="Flipper")
    config.save(cfg, path)
    assert (config.load(path)["jcmk_core"], config.load(path)["biscuit_name"]) == ("", "pager")


@pytest.mark.skipif(os.name == "nt", reason="Linux interfaces")
def test_the_nodes_second_monitor_is_not_an_adapter(tmp_path):
    for name in ("qmmon0", "qmack0"):
        (tmp_path / name / "phy80211").mkdir(parents=True)
    found = hardware.wifi_adapters(tmp_path, runner=lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
    assert [a["interface"] for a in found] == ["qmmon0"]


def test_nodes_page_pairs_a_core_and_scans_wait(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    try:
        said = []
        w.toast = lambda text, *a, **k: said.append(text)
        w.open_page("Nodes")
        cards = w.pages["Nodes"].node_modes.cards
        card = cards[JCMK]
        card.toggle()
        wait_for(lambda: len(ctl.node_modes.links[JCMK].cores()) == 2)
        card.refresh()
        assert card.cores.rowCount() == 2 and not card.picker.isHidden()
        assert not card.b_pair.isEnabled()          # with two cores nobody has picked yet
        card.cores.selectRow(1)
        card.refresh()
        assert card.chosen == OTHER.upper() and card.b_pair.isEnabled()
        # The picked core stops answering: its neighbour is not paired in its place.
        link = ctl.node_modes.links[JCMK]
        real, link.cores = link.cores, lambda: [(CORE.upper(), -48)]
        card.pair()
        assert "stopped answering" in said[-1] and not ctl.cfg["jcmk_core"]
        link.cores = real
        card.refresh()
        card.cores.selectRow(1)
        card.pair()
        assert ctl.cfg["jcmk_core"] == OTHER
        wait_for(lambda: link.state == jcmk.SCANNING)
        card.refresh()
        assert card.word.text() == "Scanning" and not card.counts.isHidden() and card.picker.isHidden()
        # A wardrive, Recon and the other node wait, and each says why.
        for toggle in (w.pages["Wardrive"].toggle, w.pages["Recon"].toggle, w.pages["Foxhunt"]._scan):
            toggle()
            assert "JCMK node mode is on" in said[-1]
        cards[BISCUIT].toggle()
        assert "one node mode at a time" in said[-1]
        assert not ctl.wardriving and not ctl.recon_running
        card.toggle()
        wait_for(lambda: not ctl.node_modes.running)
        card.refresh()
        assert card.word.text() == "Off" and not card.b_forget.isHidden()
        card.forget()
        assert ctl.cfg["jcmk_core"] == ""
        ctl.start_wardrive()
        cards[BISCUIT].toggle()
        assert "Stop the wardrive first" in said[-1] and not ctl.node_modes.running
        ctl.stop_wardrive()
        cards[BISCUIT].toggle()
        assert ctl.node_modes.running == BISCUIT
    finally:
        ctl.close()
        w.close()
    assert not ctl.node_modes.running
