"""Made-up hardware and nodes for --demo, shaped exactly as the engine reports the real ones."""

import threading
import time

from quartermaster import config, hardware
from quartermaster.nodes import FULL, MAX_TOTAL

from .devices import bundled_firmware


def demo_hardware(adapters):
    return {
        "adapters": list(adapters),
        "bluetooth": [{"name": "hci0", "external": False, "label": "Built-in Bluetooth"},
                      {"name": "hci1", "external": True, "label": "Realtek Bluetooth 5.3 Radio"}],
        "gps_ports": [{"path": "/dev/ttyACM0", "kind": "usb", "usb_id": "1546:01a8", "label": "u-blox GPS",
                       "likely": True}],
        "serial_ports": [{"name": "ttyACM2", "path": "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit-if00",
                          "real": "/dev/ttyACM2", "native": True, "usb_id": "303a:1001"}],
        "sdr": [{"usb_id": "0bda:2838", "label": "RTL-SDR Blog V4", "port": "1-3"}],
        "decoder": "readsb",
        "stalled": [{"usb_id": "0bda:8812", "label": "RTL8812AU dual-band (ALFA AWUS036ACH)", "port": "1-4",
                     "chip": "rtl8812au", "disc": False, "plugged": "7", "bound": []}],
        "explain": lambda item: dict(item, why="firmware", needs="", package="firmware-realtek"),
    }


def _record(node_id, **extra):
    base = {"id": node_id, "name": "", "configured": False, "connected": True, "port": "", "state": "",
            "capabilities": ["espnow"], "ble": True, "led": "", "wireless": False, "hub": False, "hub_ready": False,
            "wireless_nodes": 0, "link_rssi": None, "via": None, "hops": 1, "in_use": False, "plan_version": 0,
            "plan_channels": [], "plan_bands": [], "networks": 0, "devices": 0, "sweeps": 0, "sweep_seconds": None,
            "last_heard": 0.4, "dropped": 0, "lost": 0, "bad": 0, "late": 0, "error": "", "note": "",
            "updating": False, "board": "xiao-c5", "firmware": bundled_firmware() or "1.2.0", "chip": "ESP32-C5",
            "flash_mb": 8, "psram_mb": 8}
    base.update(extra)
    return base


class DemoNodes:
    """The NodeManager calls the app makes, over a few made-up boards."""

    sys_tty = hardware.SYS_TTY

    def __init__(self):
        self.lock = threading.Lock()
        self.error = ""
        self.on_change = self.on_key = None
        self.pair_until = 0.0
        self.nodes = {
            "c5a1f00d01": _record("c5a1f00d01", name="Roof XIAO", configured=True, port="/dev/ttyACM1",
                                  state="run", networks=212, devices=31, sweeps=88, sweep_seconds=2.6,
                                  plan_channels=[1, 6, 11, 36, 149], plan_bands=["2.4", "5"], led="gpio,27,1"),
            "c5b2e00d02": _record("c5b2e00d02", name="Dash hub", configured=True, port="/dev/ttyACM3", hub=True,
                                  hub_ready=True, wireless_nodes=1, board="devkitc-c5", led="ws2812,27"),
            "c6c3d00d03": _record("c6c3d00d03", name="Trunk C6", configured=True, wireless=True, port="",
                                  via="c5b2e00d02", link_rssi=-61, state="run", networks=97, board="xiao-c6",
                                  chip="ESP32-C6", plan_channels=[3, 8, 13], plan_bands=["2.4"]),
            "c5d4c00d04": _record("c5d4c00d04", port="/dev/ttyACM2", firmware="1.1.0", error="", board="stamp-c5"),
        }
        self.joins = {}

    def _list(self, configured):
        with self.lock:
            return [dict(n) for n in self.nodes.values() if n["configured"] == configured]

    def start(self):
        pass

    def stop(self):
        pass

    def set_country(self, country):
        self.country = country

    def known(self):
        return self._list(True)

    def found(self):
        return self._list(False)

    def node(self, node_id):
        with self.lock:
            return dict(self.nodes[node_id])

    def entries(self):
        return [{"id": n["id"], "name": n["name"], "ble": n["ble"]} for n in self.known()]

    def names(self):
        return {n["id"]: n["name"] for n in self.known() if n["wireless"]}

    def wireless(self):
        return sum(1 for n in self.known() if n["wireless"])

    def stranded(self, node_id):
        return 0 if self.node(node_id)["hub"] else self.wireless()

    def add(self, node_id, name=""):
        with self.lock:
            if sum(1 for n in self.nodes.values() if n["configured"]) >= MAX_TOTAL:
                raise ValueError(FULL)
            self.nodes[node_id].update(configured=True, name=name[:config.NODE_NAME_MAX])

    def remove(self, node_id):
        with self.lock:
            node = self.nodes[node_id]
            if node["wireless"]:
                del self.nodes[node_id]
            else:
                node.update(configured=False, hub=False, hub_ready=False)

    def rename(self, node_id, name):
        with self.lock:
            self.nodes[node_id]["name"] = " ".join(str(name).split())[:config.NODE_NAME_MAX]

    def set_ble(self, node_id, on):
        with self.lock:
            self.nodes[node_id]["ble"] = bool(on)

    def set_led(self, node_id, led):
        with self.lock:
            self.nodes[node_id]["led"] = led

    def set_hub(self, node_id, on):
        with self.lock:
            for n in self.nodes.values():
                if on:
                    n.update(hub=False, hub_ready=False)
            self.nodes[node_id].update(hub=bool(on), hub_ready=bool(on))

    def hub(self):
        hub = next((n for n in self.known() if n["hub"]), None)
        if hub is None:
            return None
        return {"id": hub["id"], "name": hub["name"], "connected": True, "ready": True, "error": "",
                "pairing": max(0, int(self.pair_until - time.monotonic() + 0.999)), "nodes": 1, "note": ""}

    def pair(self, seconds=120):
        self.pair_until = time.monotonic() + seconds
        if seconds:
            self.joins["c3e5b00d05"] = {"id": "c3e5b00d05", "board": "mini-c3", "firmware": bundled_firmware(),
                                        "at": time.monotonic()}
        else:
            self.joins.clear()
        return True

    def joining(self):
        return [dict(j, adding=False) for j in self.joins.values() if j["id"] not in self.nodes]

    def admit(self, node_id, name=""):
        join = self.joins.pop(node_id, None)
        if join is None:
            return False
        with self.lock:
            self.nodes[node_id] = _record(node_id, name=name, configured=True, wireless=True, port="",
                                          board=join["board"], chip="ESP32-C3", via="c5b2e00d02", link_rssi=-70)
        return True

    def identify(self, node_id, seconds=5):
        node = self.node(node_id)
        return node["connected"]

    def release(self, node_id):
        with self.lock:
            node = self.nodes.get(node_id)
            if node is None or not node["port"]:
                return None
            node["updating"] = True
            return node["port"]

    def take_back(self, path):
        with self.lock:
            for n in self.nodes.values():
                if n["port"] == path:
                    n.update(updating=False, firmware=bundled_firmware() or n["firmware"])


class DemoFlasher:
    """Pretends to write the firmware, at the pace of a real board."""

    chip_key = "esp32c5"     # the chip every made-up board answers as

    def __init__(self, path, *args, **kwargs):
        self.path = path
        self.chip = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def connect(self, native):
        time.sleep(0.3)
        self.chip = type("Chip", (), {"key": self.chip_key, "name": "ESP32-C5"})()

    def install(self, manifest, mode, progress=None):
        total = 1_200_000
        for done in range(0, total + 1, 120_000):
            if progress:
                progress(done, total)
            time.sleep(0.12)


class DemoCountry:
    def start(self):
        pass

    def hold(self):
        return False


class DemoHelper:
    """A radio helper for --demo: one 6 GHz adapter, a Biscuit that adds the node, and two JCMK cores."""

    CORES = [["30:ED:A0:5C:41:0B", -48], ["30:ED:A0:61:7F:22", -77]]

    def __init__(self):
        self.closed, self.biscuit, self.core = threading.Event(), None, None

    def request(self, cmd, **args):
        if cmd == "adapters":
            return {"adapters": [{"interface": "wlan1", "usb": True, "monitor": True, "connected": False,
                                  "default_route": False, "driver": "mt7921u", "freqs": [2437, 5955]}]}
        if cmd == "monitor_start":
            return {"vif": "qmmon0"}
        if cmd == "jcmk_pair":
            self.core = args["core"]
        if cmd in ("biscuit_node", "jcmk_node"):
            self.core = args.get("core")
            threading.Thread(target=self._run, args=(cmd == "jcmk_node", bool(args.get("tag"))), daemon=True,
                             name="demo-node").start()
            return {"channels": 59, "answers": True}
        return {}

    def _run(self, jcmk, tag):
        ticks = heard = 0
        while not self.closed.wait(0.5):
            sink = self.biscuit
            if sink is None:
                return
            if jcmk and self.core is None:
                sink({"kind": "status", "state": "pairing", "cores": self.CORES})
                continue
            ticks += 1
            state = "scanning" if ticks > 4 else "joined" if ticks > 2 and not jcmk else "searching"
            heard += 3 if state == "scanning" else 0
            sent = max(0, heard - 4)
            sink(dict({"kind": "status", "state": state, "heard": heard, "sent": sent, "updates": sent * 3,
                       "queued": heard - sent, "last_contact_age": 0.4, "last_ack_age": 0.4,
                       "channel": 5 + 16 * (ticks % 14) if state == "scanning" else None},
                      **({} if jcmk else {"name": "Biscuit Pro 4C1E" if ticks > 2 else "",
                                          "firmware": "Pager:v1.1.0" + (" QUARTERMASTER" if tag else "")})))

    def close(self):
        self.closed.set()
