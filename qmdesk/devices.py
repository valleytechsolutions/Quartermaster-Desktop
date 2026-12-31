"""Everything plugged in, kept fresh off the screen thread: Wi-Fi adapters (and the ones that cannot start, with why
and the fix), Bluetooth radios, GPS ports, RTL-SDR sticks, and ESP32 boards. Also flashing the node firmware onto a
board on a worker thread.

The hardware watch, the serial port scan and the flash job follow Quartermaster's own (quartermaster/ui/app.py), so
a board, adapter or node behaves here as it does on the CardputerZero and the Pi.
"""

import functools
import json
import os
from pathlib import Path
import threading
import time

from quartermaster import adsb, faults, flasher, hardware, updates_check
from quartermaster.nodes import CHIP_NAMES, NEWER, NO_HUB, OLDER, chip_of

from . import WINDOWS

STALL_SECONDS = 8.0
PORT_WAIT, PORT_STEP = 6.0, 0.3
GONE = "The node is not plugged in any more. Plug it in again and retry."
BUSY = "Something else is using this board's port. Plug the board in again and retry."

BOARD_NAMES = {"stamp-c5": "Stamp-C5"}
# Wireless nodes may run other wardriver firmware that speaks the node protocol.
FOREIGN = {"jcmk": "C5 Wardriver", "jcmk6g": "C5 Wardriver", "piglet": "Piglet"}
# The status light of each board, as #LED takes it, with its name.
LIGHTS = {
    "c5": (("gpio,27,1", "XIAO ESP32-C5"), ("ws2812,27", "ESP32-C5-DevKitC-1"), ("gpio,28", "Stamp-C5"),
           ("none", "No light")),
    "c3": (("ws2812,8", "ESP32-C3-DevKitM-1"), ("gpio,8,1", "ESP32-C3 Super Mini"), ("none", "No light")),
    "c6": (("gpio,15,1", "XIAO ESP32-C6"), ("ws2812,8", "ESP32-C6-DevKitC-1"), ("none", "No light")),
    "s3": (("gpio,21,1", "XIAO ESP32-S3"), ("ws2812,48", "ESP32-S3-DevKitC-1"),
           ("ws2812,38", "ESP32-S3-DevKitC-1 v1.1"), ("none", "No light")),
}
# The boards the node firmware runs on, as the Flash step offers them: (name, chip, status light, download mode).
HOLD_BOOT = "Hold BOOT while you plug it in."
BOOT_RESET = "Hold BOOT and press RESET, then let go of BOOT."
FLASH_BOARDS = (
    ("Seeed XIAO ESP32-C5", "esp32c5", "gpio,27,1", HOLD_BOOT),
    ("ESP32-C5-DevKitC-1", "esp32c5", "ws2812,27", BOOT_RESET),
    ("M5Stack Stamp-C5", "esp32c5", "gpio,28", "Hold G28 to GND while you plug it in."),
    ("Another ESP32-C5 board", "esp32c5", "", HOLD_BOOT + " Or: " + BOOT_RESET),
    ("ESP32-C3 Super Mini", "esp32c3", "gpio,8,1", HOLD_BOOT),
    ("ESP32-C3-DevKitM-1", "esp32c3", "ws2812,8", BOOT_RESET),
    ("Another ESP32-C3 board", "esp32c3", "", HOLD_BOOT + " Or: " + BOOT_RESET),
    ("Seeed XIAO ESP32-C6", "esp32c6", "gpio,15,1", HOLD_BOOT),
    ("ESP32-C6-DevKitC-1", "esp32c6", "ws2812,8", BOOT_RESET),
    ("Another ESP32-C6 board", "esp32c6", "", HOLD_BOOT + " Or: " + BOOT_RESET),
    ("Seeed XIAO ESP32-S3", "esp32s3", "gpio,21,1", HOLD_BOOT),
    ("ESP32-S3-DevKitC-1", "esp32s3", "ws2812,48", BOOT_RESET),
    ("ESP32-S3-DevKitC-1 v1.1", "esp32s3", "ws2812,38", BOOT_RESET),
    ("Another ESP32-S3 board", "esp32s3", "", HOLD_BOOT + " Or: " + BOOT_RESET),
)
CHIP_KEYS = {"c5": "esp32c5", "c3": "esp32c3", "c6": "esp32c6", "s3": "esp32s3"}
CHIP_LABELS = {"esp32c5": "ESP32-C5", "esp32c3": "ESP32-C3", "esp32c6": "ESP32-C6", "esp32s3": "ESP32-S3"}
BOARD_LIGHTS = {"xiao-c5": "gpio,27,1", "devkitc-c5": "ws2812,27", "stamp-c5": "gpio,28"}
MISMATCH = "This board is an %s, not the %s you picked. Pick the %s board in step 2 and flash again."


def board_choices_for(node):
    """The index in FLASH_BOARDS that fits a node already known, or None when its board is not known."""
    if node is None:
        return None
    chip = CHIP_KEYS.get(chip_of(node.get("board") or ""))
    if chip is None:
        return None
    led = node.get("led") or BOARD_LIGHTS.get(node.get("board") or "")
    for i, (_, key, light, _) in enumerate(FLASH_BOARDS):
        if key == chip and light and light == led:
            return i
    return next(i for i, board in enumerate(FLASH_BOARDS) if board[1] == chip and not board[2])


BOOT_HELP = ("XIAO: hold BOOT while you plug it in.", "Stamp-C5: hold G28 to GND while you plug it in.",
             "DevKit: hold BOOT and press RESET.")
PERMANENT = tuple(getattr(flasher, name) for name in ("NOT_C5", "TOO_BIG", "DAMAGED", "NO_SERIAL")
                  if hasattr(flasher, name))


@functools.lru_cache(maxsize=1)
def bundled_firmware():
    """The version of the node firmware that came with the engine."""
    try:
        with open(flasher.MANIFEST, encoding="utf-8") as f:
            return str(json.load(f)["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def foreign(node):
    return FOREIGN.get(node.get("firmware") or "", "")


def board_name(node):
    board = node.get("board") or ""
    return foreign(node) or BOARD_NAMES.get(board) or CHIP_NAMES.get(chip_of(board), "ESP32")


def default_name(node):
    return "%s %s" % (board_name(node), node["id"][-4:].upper())


def lights_of(node):
    return LIGHTS.get(chip_of(node.get("board")), LIGHTS["c5"])


def old_firmware(node):
    if foreign(node):
        return False
    return node["error"] == OLDER or updates_check.newer(bundled_firmware(), node["firmware"] or "")


def node_state(node):
    """(word, tone) for a node: tone is "ok", "warn", "bad" or ""."""
    if node["updating"]:
        return "Updating", "warn"
    if not node["connected"] and node.get("wireless"):
        return ("Waiting for the hub", "") if node["error"] == NO_HUB else ("Not heard", "")
    if not node["connected"]:
        return "Not plugged in", ""
    if node["error"] == OLDER:
        return "Old firmware", "warn"
    if node["error"] == NEWER:
        return "Newer firmware", "warn"
    if node.get("hub"):
        return ("Hub", "ok") if node["hub_ready"] else ("Hub starting", "warn")
    if node["state"] == "run":
        return "Scanning", "ok"
    if old_firmware(node):
        return "Old firmware", "warn"
    return "Ready", "ok"


def serial_ports(sys_tty=hardware.SYS_TTY, dev=Path("/dev"), by_id=hardware.BY_ID):
    """USB serial ports an ESP32 board may be on: its own USB port first, then the bridges such boards use."""
    if os.name == "nt" and sys_tty == hardware.SYS_TTY and Path(dev) == Path("/dev"):
        found = [dict(port, native=port["usb_id"] == hardware.NODE_NATIVE) for port in hardware.windows_serial()
                 if not port.get("adsbee") and (port["usb_id"] == hardware.NODE_NATIVE or
                                                port["usb_id"] in hardware.NODE_BRIDGES)]
        return sorted(found, key=lambda port: not port["native"])
    links = hardware.by_id_links(by_id)
    found = []
    for name in hardware.usb_serial_names(sys_tty):
        if hardware.is_adsbee_serial(name, sys_tty):
            continue
        usb_id = hardware.usb_id_of(name, sys_tty)
        if usb_id != hardware.NODE_NATIVE and usb_id not in hardware.NODE_BRIDGES:
            continue
        real = os.path.realpath(str(Path(dev) / name))
        found.append({"name": name, "path": links.get(real, str(Path(dev) / name)), "real": real,
                      "native": usb_id == hardware.NODE_NATIVE, "usb_id": usb_id})
    return sorted(found, key=lambda port: not port["native"])


class HardwareWatch:
    """Looks at what is plugged in every few seconds, in its own thread. .changes lists what came and went."""

    def __init__(self, interval=4.0, reader=None):
        self.interval = interval
        self.reader = reader or read_hardware
        self.adapters, self.bluetooth, self.gps_ports, self.stalled = [], [], [], []
        self.serial_ports, self.sdr, self.decoder, self.adsbees = [], [], "", []
        self.changes = []
        self.checked = 0.0
        self._since, self._why = {}, {}
        self._seen = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def refresh(self):
        found = self.reader()
        now = time.monotonic()
        # A driver needs a few seconds after plugging in; only a lasting stall is worth a warning.
        stalls = {(item["port"], item["usb_id"], item.get("plugged", "")): item for item in found.pop("stalled", [])}
        self._since = {key: self._since.get(key, now) for key in stalls}
        lasting = [key for key in stalls if now - self._since[key] >= STALL_SECONDS]
        explain = found.pop("explain", hardware.explain)
        self._why = {key: self._why.get(key) or explain(stalls[key]) for key in lasting}
        with self._lock:
            for key, value in found.items():
                setattr(self, key, value)
            self.stalled = [self._why[key] for key in lasting]
            seen = self._names()
            if self._seen is not None:
                self.changes += [("added", name) for name in sorted(seen - self._seen)]
                self.changes += [("removed", name) for name in sorted(self._seen - seen)]
            self._seen = seen
            self.checked = now

    def _names(self):
        names = {"Wi-Fi %s" % (a.get("label") or a["interface"]) for a in self.adapters}
        names |= {"Bluetooth %s (%s)" % (b.get("label") or "adapter", b.get("name", "")) for b in self.bluetooth}
        names |= {"SDR %s" % (s.get("label") or "RTL-SDR") for s in self.sdr}
        names |= {"ESP32 board on %s" % p["name"] for p in self.serial_ports}
        names |= {"ADSBee on %s" % p["path"] for p in self.adsbees}
        names |= {"GPS %s" % g["label"] for g in self.gps_ports if g.get("likely")}
        return names

    def add_change(self, kind, name):
        """Something another watcher found or lost ("added" or "removed"), shown with the rest."""
        with self._lock:
            self.changes.append((kind, name))

    def take_changes(self):
        with self._lock:
            changes, self.changes = self.changes, []
        return changes

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="hardware")
            self._thread.start()

    def _loop(self):
        while True:
            try:
                self.refresh()
            except Exception:
                faults.note("Hardware check")
            if self._stop.wait(self.interval):
                return

    def stop(self):
        self._stop.set()


def read_hardware():
    out = {"sdr": [], "decoder": "", "stalled": []}
    readers = [("adapters", hardware.wifi_adapters), ("bluetooth", hardware.bluetooth_adapters),
               ("gps_ports", lambda: hardware.gps_candidates(cardputer=False)), ("serial_ports", serial_ports),
               ("adsbees", hardware.adsbee_receivers)]
    if not WINDOWS:
        readers.extend((("sdr", hardware.rtl_sdr_dongles), ("decoder", adsb.find_decoder),
                        ("stalled", hardware.stalled_usb_adapters)))
    for key, read in readers:
        try:
            out[key] = read()
        except OSError:
            out[key] = "" if key == "decoder" else []
    return out


def flash_targets(nodes, watch, gps_source="auto"):
    """What can be flashed: the nodes plugged in, then the ports of ESP32 boards that run no node firmware."""
    ports = {port["real"]: port for port in watch.serial_ports}
    targets = []
    gps = hardware.gps_device(gps_source)
    if nodes is not None:
        for node in nodes.known() + nodes.found():
            if not node["connected"] or not node["port"] or hardware.serial_key(node["port"]) == gps:
                continue
            port = ports.pop(hardware.serial_key(node["port"]), None)
            targets.append({"node": node["id"], "path": node["port"], "native": port["native"] if port else True,
                            "title": node["name"] if node["configured"] else default_name(node),
                            "detail": "Firmware %s, can update to %s" % (node["firmware"], bundled_firmware())
                            if old_firmware(node) else "Node firmware %s, up to date" % node["firmware"],
                            "mode": "update", "configured": node["configured"]})
    for port in ports.values():
        if hardware.port_mark(port["real"]) in ("gps", "node", "lora") or port["real"] == gps:
            continue
        targets.append({"node": None, "path": port["path"], "native": port["native"],
                        "title": "%s on %s" % ("ESP32 board" if port["native"] else "USB serial board", port["name"]),
                        "detail": "No node firmware yet", "mode": "first", "configured": False})
    return targets


class FlashJob:
    """Flashes one board on a worker thread. state is "starting", "writing", "done" or "failed" (with .error)."""

    def __init__(self, nodes, target, mode, flasher_class=flasher.Flasher, manifest=flasher.MANIFEST, chip=None):
        self.nodes, self.target, self.mode = nodes, target, mode
        self.chip = chip      # the chip the user picked; flashing stops before writing anything if the board differs
        self.flasher_class, self.manifest = flasher_class, manifest
        self.state, self.error, self.waiting = "starting", "", False
        self.done = self.total = 0
        self.path = target["path"]
        self._thread = None

    @property
    def fraction(self):
        return self.done / self.total if self.total else 0.0

    @property
    def needs_boot(self):
        return self.error in (flasher.NO_ANSWER, flasher.UNREADY)

    @property
    def permanent(self):
        return self.error in PERMANENT

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True, name="flash")
        self._thread.start()
        return self

    def wait(self, seconds):
        if self._thread is not None:
            self._thread.join(seconds)

    def native(self, path):
        name = os.path.basename(os.path.realpath(path))
        usb_id = hardware.usb_id_of(name, getattr(self.nodes, "sys_tty", hardware.SYS_TTY))
        return usb_id == hardware.NODE_NATIVE if usb_id else self.target["native"]

    def node_on(self, path):
        if self.nodes is None:
            return None
        real = hardware.serial_key(path)
        return next((node["id"] for node in self.nodes.known() + self.nodes.found()
                     if node["connected"] and hardware.serial_key(node["port"]) == real), None)

    def hold(self, path):
        deadline = time.monotonic() + PORT_WAIT
        while not hardware.hold_port(path, "flash"):
            node_id = self.node_on(path)
            if node_id is not None:
                return node_id
            if time.monotonic() >= deadline:
                raise flasher.FlashError(BUSY)
            self.waiting = True
            time.sleep(PORT_STEP)
        self.waiting = False
        return None

    def progress(self, done, total):
        self.done, self.total = done, total

    def run(self):
        error, held, path = "", False, None
        try:
            node_id = self.target["node"]
            if node_id is None:
                node_id = self.hold(self.target["path"])
                held = node_id is None
                path = self.target["path"] if held else None
            if node_id is not None:
                self.waiting = False
                path = self.nodes.release(node_id)
                if path is None:
                    raise flasher.FlashError(GONE)
            self.path = path
            with self.flasher_class(path) as board:
                board.connect(self.native(path))
                found = getattr(getattr(board, "chip", None), "key", None)
                if self.chip and found and found != self.chip:
                    raise flasher.FlashError(MISMATCH % (CHIP_LABELS.get(found, found),
                                                         CHIP_LABELS.get(self.chip, self.chip),
                                                         CHIP_LABELS.get(found, found)))
                self.state = "writing"
                board.install(self.manifest, self.mode, progress=self.progress)
        except flasher.FlashError as exc:
            error = str(exc) or flasher.FAILED
        except Exception:
            faults.note("Flashing a node")
            error = flasher.FAILED
        finally:
            if held:
                hardware.let_go_port(path, "flash")
            if path is not None and self.nodes is not None:
                self.nodes.take_back(path)
        self.error = error
        self.state = "failed" if error else "done"
