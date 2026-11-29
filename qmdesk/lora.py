"""LoRa radios on USB: a Meshtastic or MeshCore node plugged into the computer is found by itself, listened to,
put on the map and logged. No Qt here.

What is found
    Any USB serial port of a maker LoRa boards use (nRF52, ESP32, RP2040 and the USB bridges on them) is asked, once
    it is free, whether a Meshtastic node (its serial API) or a MeshCore companion radio (its USB protocol) is there.
    A port that a Quartermaster node, a GPS or a Dragon Detector answered on is never asked, and a port the GPS or the
    node hub holds is left alone until they let go of it.

Listen only
    Quartermaster asks the radio what it knows and what it hears, over the USB cable. It never sends anything over
    the air and never changes the radio's settings. The radio keeps doing what its own settings say: a Meshtastic
    node announces itself now and then unless it is set to CLIENT_MUTE or its transmit is off. The Nodes and LoRa
    pages say which.

What is kept
    Every node heard over the air, with its best and latest signal, its hops, the position it gave of itself and the
    places it was heard from. Nodes the radio already knew (its node list, its contacts) are shown apart, as they
    were not heard here. Nodes heard through the internet (MQTT) are left out, as the engine leaves them out.

What is written, in the logs folder
    quartermaster_<stem>.mesh.json.gz and .mesh.csv: the engine's own mesh format, for WDGWars and Wardrift, written
    by the engine's mesh.write. quartermaster_<stem>.lora.jsonl: every packet, one JSON object per line (FORMAT). The
    stem is the wardrive's when one runs, so a drive's Wi-Fi, mesh and packet logs sit together; between wardrives
    the stem is the time listening started. While a segment is open, its packets go to a hidden .part file and its
    nodes to a hidden journal, which the next start finishes after a crash or a power cut. Message text is never
    written: only that a text was sent.
"""

from collections import Counter, deque
import json
import math
import os
from pathlib import Path
import random
import struct
import threading
import time

from quartermaster import faults, hardware, mesh, meshpackets, wigle

FORMAT = "quartermaster-lora-1"
PACKET_GLOB = "quartermaster_*.lora.jsonl"
PART_PREFIX = ".qmdesk-lora_"
BAUD = 115200
SCAN_SECONDS = 3.0
SETTLE_SECONDS = 8.0          # a new port is left to the GPS and the node hub this long first
RETRIES = (10.0, 30.0, 90.0, 300.0)
JOURNAL_SECONDS = 30.0
HEARTBEAT_SECONDS = 60.0
PACKET_LIMIT = 2000           # packets kept in memory for the page
HEARD_LIMIT = 240             # places each node was heard from
HEARD_STEP_M = 40.0           # a new place once you have moved this far
SEGMENT_LINES = 400000        # more packets than this in one segment start a new one
GONE_AFTER = 3600.0

# Makers of the USB parts LoRa boards use: Adafruit/nRF52 bootloaders (RAK4631, T-Echo, many DIY), Seeed (T1000-E,
# Wio Tracker), Espressif's own USB (Station G2, Heltec V3/V4, T-Deck, T3-S3), Nordic, Raspberry Pi RP2040, and
# the CP210x and CH34x bridges of the older ESP32 boards (Heltec V2/V3, T-Beam, T-LoRa).
LORA_VIDS = frozenset({"239a", "2886", "303a", "1915", "2e8a", "10c4", "1a86", "1209"})

MESHTASTIC, MESHCORE = "meshtastic", "meshcore"
NETWORK_NAMES = {MESHTASTIC: "Meshtastic", MESHCORE: "MeshCore"}

# Meshtastic's protobufs (mesh.proto, portnums.proto, config.proto, telemetry.proto): the fields read here.
PORTS = {1: "text", 3: "position", 4: "nodeinfo", 5: "routing", 6: "admin", 7: "text", 8: "waypoint", 10: "detection",
         11: "alert", 32: "reply", 34: "paxcounter", 64: "serial", 65: "store_forward", 66: "range_test",
         67: "telemetry", 70: "traceroute", 71: "neighbors", 73: "map_report"}
REGIONS = {0: "Unset", 1: "US", 2: "EU 433", 3: "EU 868", 4: "CN", 5: "JP", 6: "ANZ", 7: "KR", 8: "TW", 9: "RU",
           10: "IN", 11: "NZ 865", 12: "TH", 13: "2.4 GHz", 14: "UA 433", 15: "UA 868", 16: "MY 433", 17: "MY 919",
           18: "SG 923"}
PRESETS = {0: "LongFast", 1: "LongSlow", 2: "VeryLongSlow", 3: "MediumSlow", 4: "MediumFast", 5: "ShortSlow",
           6: "ShortFast", 7: "LongModerate", 8: "ShortTurbo"}
HW_MODELS = {4: "LILYGO T-Beam", 7: "LILYGO T-Echo", 9: "RAK WisBlock 4631", 31: "Station G2", 43: "Heltec V3",
             48: "Heltec Wireless Tracker", 50: "LILYGO T-Deck", 69: "Heltec T114", 71: "SenseCAP T1000-E"}
SPECIAL_NONCES = (69420, 69421)

# MeshCore's companion protocol (companion_radio): the commands sent and the replies read.
MC_APP_START, MC_GET_CONTACTS, MC_DEVICE_QUERY = 1, 4, 22
MC_CONTACT, MC_SELF_INFO, MC_DEVICE_INFO = 3, 5, 13
MC_PUSH_ADVERT, MC_PUSH_RX_LOG, MC_PUSH_NEW_ADVERT = 0x80, 0x88, 0x8A
MC_KINDS = {0: "request", 1: "response", 2: "text", 3: "ack", 4: "advert", 5: "group_text", 6: "group_data",
            7: "request", 8: "path", 9: "trace", 10: "multipart", 15: "other"}
MC_ROLES = meshpackets.MESHCORE_ROLES
# Only these go to the radio. None of them transmits: they ask the radio what it is, knows and hears.
MC_SAFE = frozenset({MC_APP_START, MC_GET_CONTACTS, MC_DEVICE_QUERY})

STARTING, LISTENING, GONE, FAILED = "starting", "listening", "gone", "failed"


# Protobuf, the few parts needed
def _enc_varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _pb(data):
    """{field: (wire type, value)}, or {} for bytes that are not one protobuf message."""
    if not isinstance(data, (bytes, bytearray)):
        return {}
    try:
        return meshpackets.fields(bytes(data), 256)
    except (meshpackets.Malformed, ValueError, IndexError):
        return {}


def _uint(f, n):
    item = f.get(n)
    return item[1] if item is not None and item[0] == 0 else None


def _int(f, n):
    value = _uint(f, n)
    if value is None:
        return None
    value &= 0xFFFFFFFFFFFFFFFF
    return value - (1 << 64) if value >= 1 << 63 else value


def _fixed(f, n, fmt):
    item = f.get(n)
    if item is None or item[0] != 5 or len(item[1]) != 4:
        return None
    return struct.unpack(fmt, item[1])[0]


def _float(f, n):
    value = _fixed(f, n, "<f")
    return value if value is not None and math.isfinite(value) else None


def _raw(f, n):
    item = f.get(n)
    return item[1] if item is not None and item[0] == 2 else None


def _str(f, n, limit):
    raw = _raw(f, n)
    if raw is None:
        return ""
    try:
        text = raw.decode("utf-8", errors="replace").rstrip("\x00")
    except Exception:
        return ""
    return "".join(c for c in text if c.isprintable()).strip()[:limit]


def _place(lat, lon):
    if lat is None or lon is None or not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    return round(lat, 7), round(lon, 7)


def _position(body):
    """A Meshtastic Position: {"position": (lat, lon), "altitude", "precision"} or {}."""
    f = _pb(body)
    lat, lon = _fixed(f, 1, "<i"), _fixed(f, 2, "<i")
    if lat is None or lon is None or meshpackets.INT32_MAX in (abs(lat), abs(lon)):
        return {}
    place = _place(lat / 1e7, lon / 1e7)
    if place is None:
        return {}
    out = {"position": place}
    altitude = _int(f, 3)
    if altitude is not None and -1000 < altitude < 20000:
        out["altitude"] = altitude
    precision = _uint(f, 23)
    if precision:
        out["precision"] = precision
    return out


def _user(body, source=None):
    """A Meshtastic User: names, role, hardware and public key."""
    f = _pb(body)
    if source is not None:
        claimed = _str(f, 1, 16)
        if claimed and claimed.lower() != "!%08x" % source:
            return {}
    out = {"name": _str(f, 2, 40), "short": _str(f, 3, 8)}
    role = _uint(f, 7)
    out["role"] = meshpackets.ROLES.get(role or 0, "CLIENT")
    model = _uint(f, 5)
    if model in HW_MODELS:
        out["hw"] = HW_MODELS[model]
    key = _raw(f, 8)
    if key is not None and len(key) == 32:
        out["public_key"] = key.hex()
    return {k: v for k, v in out.items() if v}


def _telemetry(body):
    f = _pb(body)
    out = {}
    device = _pb(_raw(f, 2))
    if device:
        level = _uint(device, 1)
        if level is not None and 0 <= level <= 101:
            out["battery"] = min(int(level), 100)
        voltage = _float(device, 2)
        if voltage is not None and 0 < voltage < 30:
            out["voltage"] = round(voltage, 2)
        util = _float(device, 3)
        if util is not None and 0 <= util <= 100:
            out["channel_util"] = round(util, 1)
    env = _pb(_raw(f, 3))
    if env:
        temp = _float(env, 1)
        if temp is not None and -60 < temp < 90:
            out["temperature"] = round(temp, 1)
    return out


def meshtastic_packet(body, own=None):
    """A MeshPacket the radio passed on, as the fields a page and a log keep. None for one it sent itself."""
    f = _pb(body)
    source, dest = _fixed(f, 1, "<I"), _fixed(f, 2, "<I")
    if source in (None, 0, 0xFFFFFFFF) or source == own:
        return None
    hop_limit, hop_start = _uint(f, 9) or 0, _uint(f, 15) or 0
    out = {"network": MESHTASTIC, "node": "%08x" % source, "kind": "other",
           "to": "broadcast" if dest in (None, 0xFFFFFFFF) else "%08x" % dest,
           "channel": _uint(f, 3), "rssi": _int(f, 12), "snr": _float(f, 8),
           "hops": hop_start - hop_limit if hop_start and hop_start >= hop_limit else None,
           "via_mqtt": bool(_uint(f, 14))}
    decoded = _raw(f, 4)
    if decoded is not None:
        data = _pb(decoded)
        port = _uint(data, 1) or 0
        payload = _raw(data, 2) or b""
        out["kind"] = PORTS.get(port, "other")
        if port == 4:
            out.update(_user(payload, source))
        elif port == 3:
            out.update(_position(payload))
        elif port == 67:
            out.update(_telemetry(payload))
        elif port in (1, 7):
            out["length"] = len(payload)
    elif _raw(f, 5) is not None:
        out["kind"] = "encrypted"
    if out["rssi"] is not None and out["snr"] is None:
        out["snr"] = 0.0     # proto3 leaves out a zero
    return out


def meshtastic_nodeinfo(body):
    """A node of the radio's own node list: what it knows, not something heard here."""
    f = _pb(body)
    num = _uint(f, 1)
    if not num or num >= 0xFFFFFFFF:
        return None
    out = {"network": MESHTASTIC, "node": "%08x" % num, "via_mqtt": bool(_uint(f, 8))}
    out.update(_user(_raw(f, 2) or b""))
    out.update(_position(_raw(f, 3) or b""))
    heard = _fixed(f, 5, "<I")
    if heard and heard >= wigle.MIN_EPOCH:
        out["last_heard"] = float(heard)
    snr = _float(f, 4)
    if snr is not None:
        out["snr"] = snr
    hops = _uint(f, 9)
    if hops is not None:
        out["hops"] = hops
    out.update(_telemetry(b"\x12" + _enc_varint(len(_raw(f, 6) or b"")) + (_raw(f, 6) or b"")))
    return out


def meshtastic_lora(body):
    """The radio's LoRa settings from a Config, or None for another part of the config."""
    lora = _raw(_pb(body), 6)
    if lora is None:
        return None
    f = _pb(lora)
    region = _uint(f, 7) or 0
    preset = _uint(f, 2) or 0
    return {"region": REGIONS.get(region, "Region %d" % region),
            "preset": PRESETS.get(preset, "Preset %d" % preset) if _uint(f, 1) else "Custom",
            "transmit": bool(_uint(f, 9))}


def frame_meshtastic(payload):
    return bytes((0x94, 0xC3, len(payload) >> 8, len(payload) & 0xFF)) + payload


def want_config(nonce):
    return frame_meshtastic(b"\x18" + _enc_varint(nonce))


HEARTBEAT = frame_meshtastic(b"\x3a\x00")
WAKE = bytes([0xC3]) * 32


class Deframer:
    """Frames out of a byte stream: Meshtastic's 0x94 0xC3 + length (big end), MeshCore's '>' + length (little
    end). Bytes between frames (a boot log, noise) are skipped."""

    def __init__(self, kind, limit=None):
        self.kind = kind
        self.limit = limit or (512 if kind == MESHTASTIC else 300)
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            if self.kind == MESHTASTIC:
                start = self.buf.find(b"\x94\xc3")
                if start < 0:
                    del self.buf[:max(0, len(self.buf) - 1)]
                    return out
                del self.buf[:start]
                if len(self.buf) < 4:
                    return out
                size = (self.buf[2] << 8) | self.buf[3]
            else:
                start = self.buf.find(b">")
                if start < 0:
                    self.buf.clear()
                    return out
                del self.buf[:start]
                if len(self.buf) < 3:
                    return out
                size = self.buf[1] | (self.buf[2] << 8)
            head = 4 if self.kind == MESHTASTIC else 3
            if not 0 < size <= self.limit:
                del self.buf[:1]
                continue
            if len(self.buf) < head + size:
                return out
            out.append(bytes(self.buf[head:head + size]))
            del self.buf[:head + size]


def frame_meshcore(payload):
    if not payload or payload[0] not in MC_SAFE:
        raise ValueError("not a command Quartermaster sends")
    return b"<" + struct.pack("<H", len(payload)) + payload


APP_START = bytes([MC_APP_START, 3]) + bytes(6) + b"Quartermaster"


def _cstr(raw, limit):
    text = bytes(raw).split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    return "".join(c for c in text if c.isprintable()).strip()[:limit]


def meshcore_contact(data):
    """A contact the radio keeps (RESP_CODE_CONTACT or PUSH_CODE_NEW_ADVERT)."""
    if len(data) < 144:
        return None
    key = bytes(data[1:33])
    if not any(key):
        return None
    kind = data[33]
    path_len = struct.unpack("<b", data[35:36])[0]
    out = {"network": MESHCORE, "node": key[:8].hex(), "public_key": key.hex(), "role": MC_ROLES.get(kind, ""),
           "name": _cstr(data[100:132], 32), "hops": path_len if path_len >= 0 else None}
    lat, lon = struct.unpack("<ii", data[136:144])
    place = _place(lat / 1e6, lon / 1e6)
    if place:
        out["position"] = place
    stamps = [struct.unpack("<I", data[132:136])[0]]
    if len(data) >= 148:
        stamps.insert(0, struct.unpack("<I", data[144:148])[0])
    when = next((s for s in stamps if wigle.MIN_EPOCH <= s <= time.time() + 86400), None)
    if when:
        out["last_heard"] = float(when)
    return {k: v for k, v in out.items() if v not in ("", None) or k == "hops"}


def meshcore_self(data):
    """The companion radio's own name and LoRa settings (RESP_CODE_SELF_INFO), each only when it makes sense."""
    out = {}
    if len(data) >= 36:
        out["node"] = bytes(data[4:12]).hex()
    if len(data) >= 58:
        freq, bw = struct.unpack("<II", data[48:56])
        sf, cr = data[56], data[57]
        if 100000 <= freq <= 1000000 and 7000 <= bw <= 500000 and 5 <= sf <= 12:
            out["settings"] = "%.3f MHz · %g kHz · SF%d · CR4/%d" % (freq / 1000.0, bw / 1000.0, sf, cr)
        name = _cstr(data[58:], 32)
        if name:
            out["name"] = name
    return out


def meshcore_rx(data):
    """A raw packet the radio heard (PUSH_CODE_LOG_RX_DATA): its fields, with the node when it is a signed advert."""
    if len(data) < 5:
        return None
    snr = struct.unpack("<b", data[1:2])[0] / 4.0
    rssi = float(struct.unpack("<b", data[2:3])[0])
    raw = bytes(data[3:])
    kind = MC_KINDS.get((raw[0] >> 2) & 15, "other")
    out = {"network": MESHCORE, "node": "", "kind": kind, "to": "", "channel": None, "rssi": rssi, "snr": snr,
           "hops": None, "via_mqtt": False}
    route = raw[0] & 3
    index = 5 if route in (0, 3) else 1
    if index < len(raw) and route in (0, 1):
        out["hops"] = raw[index] & 63
    if kind == "advert":
        node = meshpackets.decode(raw, MESHCORE)
        if node is None:
            return out
        out["node"], out["hops"] = node["node"], node.get("hops")
        for key in ("public_key", "role", "name", "position"):
            if node.get(key):
                out[key] = node[key]
    return out


# The radios
def _usb_info(name, sys_tty):
    """(usb id, product words) of a tty."""
    usb_id = hardware.usb_id_of(name, sys_tty)
    product = ""
    parent = getattr(hardware, "_usb_parent", None)
    read = getattr(hardware, "_read", None)
    if parent is not None and read is not None:
        usb = parent(Path(sys_tty) / name / "device")
        if usb is not None:
            product = " ".join(x for x in (read(usb / "manufacturer"), read(usb / "product")) if x)
    return usb_id, product


def open_port(path, factory):
    try:
        return factory(path, BAUD, timeout=0.1, write_timeout=1, exclusive=True)
    except TypeError:
        return factory(path, BAUD, timeout=0.1, write_timeout=1)


class Radio:
    """One LoRa radio on one port, read by a thread of its own."""

    kind = ""

    def __init__(self, path, real, port, hub, product=""):
        self.path, self.real, self.port, self.hub = path, real, port, hub
        self.product = product
        self.name = ""
        self.model = ""
        self.firmware = ""
        self.settings = ""
        self.transmit = None       # what the radio's own settings say, when it said
        self.own = None            # the radio's own node id
        self.state, self.error = STARTING, ""
        self.packets = 0
        self.opened = time.time()
        self._stop = threading.Event()
        self._thread = None

    @property
    def label(self):
        return self.model or self.product or "%s radio" % NETWORK_NAMES[self.kind]

    def info(self):
        return {"kind": self.kind, "network": NETWORK_NAMES[self.kind], "name": self.name, "label": self.label,
                "port": os.path.basename(self.real), "path": self.path, "state": self.state, "error": self.error,
                "settings": self.settings, "firmware": self.firmware, "transmit": self.transmit,
                "packets": self.packets, "own": self.own}

    def start(self, threads=True):
        if threads:
            self._thread = threading.Thread(target=self._run, daemon=True, name="lora-%s" % self.kind)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2)
        self._close()

    def _close(self):
        port, self.port = self.port, None
        if port is not None:
            try:
                port.close()
            except Exception:
                pass

    def _run(self):
        try:
            self.state = LISTENING
            while not self._stop.is_set():
                self.step()
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            if not self._stop.is_set():
                self.state, self.error = GONE, str(getattr(exc, "strerror", None) or exc)[:120]
        except Exception:
            faults.note("LoRa radio")
            self.state = FAILED
        finally:
            self._close()
            self.hub.lost(self)

    def read(self):
        port = self.port
        if port is None:
            raise OSError("closed")
        waiting = getattr(port, "in_waiting", 0) or 0
        return port.read(max(1, min(waiting, 4096)))

    def write(self, data):
        port = self.port
        if port is not None:
            port.write(data)


class MeshtasticRadio(Radio):
    kind = MESHTASTIC

    def __init__(self, path, real, port, hub, product="", frames=(), deframer=None, nonce=None):
        super().__init__(path, real, port, hub, product)
        self.deframer = deframer or Deframer(MESHTASTIC)
        self.nonce = nonce or random.randint(1, 0x7FFFFFFF)
        self.ready = False
        self._beat = time.monotonic()
        for payload in frames:
            self.handle(payload)

    @staticmethod
    def probe(port, wait=6.0, clock=time.monotonic):
        """Ask for the radio's config three times over wait seconds (an ESP32 board may restart as its port opens).
        Returns (nonce, frames, deframer) once a Meshtastic node answers, else None."""
        nonce = random.randint(1, 0x7FFFFFFF)
        while nonce in SPECIAL_NONCES:
            nonce = random.randint(1, 0x7FFFFFFF)
        deframer, frames = Deframer(MESHTASTIC), []
        start = clock()
        asks = [start, start + wait * 0.4, start + wait * 0.8]
        while clock() - start < wait:
            if asks and clock() >= asks[0]:
                asks.pop(0)
                port.write(WAKE + want_config(nonce))
            data = port.read(512)
            for payload in deframer.feed(data or b""):
                f = _pb(payload)
                if any(n in f for n in (2, 3, 4, 5, 7, 8, 10, 13)):
                    frames.append(payload)
            if frames:
                return nonce, frames, deframer
        return None

    def step(self):
        for payload in self.deframer.feed(self.read() or b""):
            self.handle(payload)
        if time.monotonic() - self._beat >= HEARTBEAT_SECONDS:
            self._beat = time.monotonic()
            self.write(HEARTBEAT)

    def handle(self, payload):
        f = _pb(payload)
        if 3 in f:
            own = _uint(_pb(_raw(f, 3)), 1)
            if own:
                self.own = "%08x" % own
        if 13 in f:
            meta = _pb(_raw(f, 13))
            self.firmware = _str(meta, 1, 24) or self.firmware
        if 5 in f:
            lora = meshtastic_lora(_raw(f, 5) or b"")
            if lora is not None:
                self.settings = "%s · %s" % (lora["region"], lora["preset"])
                self.transmit = lora["transmit"]
        if 4 in f:
            node = meshtastic_nodeinfo(_raw(f, 4) or b"")
            if node is not None:
                if node["node"] == self.own:
                    self.name = node.get("name") or self.name
                    self.model = node.get("hw") or self.model
                else:
                    self.hub.known(self, node)
        if 2 in f:
            own = int(self.own, 16) if self.own else None
            packet = meshtastic_packet(_raw(f, 2) or b"", own)
            if packet is not None:
                self.packets += 1
                self.hub.heard(self, packet)
        if _uint(f, 7) == self.nonce:
            self.ready = True
        if _uint(f, 8):
            # The radio restarted: ask again for what it knows.
            self.write(WAKE + want_config(self.nonce))


class MeshCoreRadio(Radio):
    kind = MESHCORE

    def __init__(self, path, real, port, hub, product="", frames=(), deframer=None):
        super().__init__(path, real, port, hub, product)
        self.deframer = deframer or Deframer(MESHCORE)
        self._contacts_at = 0.0
        self._want_contacts = True
        for payload in frames:
            self.handle(payload)

    @staticmethod
    def probe(port, wait=3.0, clock=time.monotonic):
        deframer = Deframer(MESHCORE)
        start = clock()
        port.write(frame_meshcore(APP_START))
        while clock() - start < wait:
            for payload in deframer.feed(port.read(512) or b""):
                if payload and payload[0] == MC_SELF_INFO and len(payload) >= 36:
                    return [payload], deframer
        return None

    def step(self):
        for payload in self.deframer.feed(self.read() or b""):
            self.handle(payload)
        if self._want_contacts and time.monotonic() - self._contacts_at >= 10.0:
            self._want_contacts = False
            self._contacts_at = time.monotonic()
            self.write(frame_meshcore(bytes([MC_GET_CONTACTS])))
            if not self.model:
                self.write(frame_meshcore(bytes([MC_DEVICE_QUERY, 3])))

    def handle(self, payload):
        code = payload[0]
        if code == MC_SELF_INFO:
            info = meshcore_self(payload)
            self.own = info.get("node", self.own)
            self.name = info.get("name", self.name)
            self.settings = info.get("settings", self.settings)
        elif code == MC_DEVICE_INFO and len(payload) >= 60:
            self.model = _cstr(payload[20:60], 40) or self.model
            self.firmware = _cstr(payload[60:80], 20) or self.firmware
        elif code in (MC_CONTACT, MC_PUSH_NEW_ADVERT):
            node = meshcore_contact(payload)
            if node is not None and node["node"] != self.own:
                self.hub.known(self, node)
        elif code == MC_PUSH_ADVERT:
            self._want_contacts = True     # a contact changed: read the list again, at most every 10 s
        elif code == MC_PUSH_RX_LOG:
            packet = meshcore_rx(payload)
            if packet is not None and packet.get("node") != self.own:
                self.packets += 1
                self.hub.heard(self, packet)


# What was heard
class Node:
    """One node, heard here or known from a radio's memory."""

    def __init__(self, network, node_id):
        self.network, self.id = network, node_id
        self.name = self.short = self.role = self.hw = self.public_key = ""
        self.first = self.last = None          # heard over the air here
        self.known = None                      # when a radio says it last heard it
        self.packets = 0
        self.kinds = Counter()
        self.rssi = self.snr = self.best_rssi = self.best_snr = None
        self.hops = self.min_hops = None
        self.position = None                   # (lat, lon, when, altitude) as the node gave it
        self.heard = []                        # [(lat, lon, rssi, when)]: where you were when it was heard
        self.battery = self.voltage = self.temperature = None
        self.radios = set()

    @property
    def live(self):
        return self.last is not None

    def learn(self, info, when):
        for key, attr, limit in (("name", "name", 40), ("short", "short", 8), ("role", "role", 16),
                                 ("hw", "hw", 40), ("public_key", "public_key", 64)):
            value = info.get(key)
            if isinstance(value, str) and value:
                setattr(self, attr, value[:limit])
        for key in ("battery", "voltage", "temperature"):
            if info.get(key) is not None:
                setattr(self, key, info[key])
        place = info.get("position")
        if place:
            stamp = info.get("last_heard") if info.get("last_heard") else when
            if self.position is None or stamp >= self.position[2]:
                self.position = (place[0], place[1], stamp, info.get("altitude"))

    def hear(self, packet, when, place):
        self.first = when if self.first is None else min(self.first, when)
        self.last = when if self.last is None else max(self.last, when)
        self.packets += 1
        self.kinds[packet.get("kind") or "other"] += 1
        rssi, snr = packet.get("rssi"), packet.get("snr")
        self.rssi, self.snr = rssi, snr
        if rssi is not None and (self.best_rssi is None or rssi > self.best_rssi):
            self.best_rssi = rssi
        if snr is not None and (self.best_snr is None or snr > self.best_snr):
            self.best_snr = snr
        hops = packet.get("hops")
        self.hops = hops
        if isinstance(hops, int) and (self.min_hops is None or hops < self.min_hops):
            self.min_hops = hops
        if place is not None and rssi is not None:
            here = (place[0], place[1], rssi, when)
            if self.heard and _metres(self.heard[-1][:2], place[:2]) < HEARD_STEP_M:
                if rssi > self.heard[-1][2]:
                    self.heard[-1] = here
            else:
                self.heard.append(here)
                if len(self.heard) > HEARD_LIMIT:
                    # Keep the strongest half of the oldest places, and every recent one.
                    old = sorted(self.heard[:HEARD_LIMIT // 2], key=lambda h: -h[2])[:HEARD_LIMIT // 4]
                    self.heard = sorted(old, key=lambda h: h[3]) + self.heard[HEARD_LIMIT // 2:]
        self.learn(packet, when)

    def strongest(self):
        """Where you were when it was heard strongest: (lat, lon, rssi, when) or None."""
        return max(self.heard, key=lambda h: h[2]) if self.heard else None

    def row(self):
        return {"key": (self.network, self.id), "network": self.network, "id": self.id, "name": self.name,
                "short": self.short, "role": self.role, "hw": self.hw, "live": self.live, "first": self.first,
                "last": self.last, "known": self.known, "packets": self.packets, "kinds": dict(self.kinds),
                "rssi": self.rssi, "snr": self.snr, "best_rssi": self.best_rssi, "best_snr": self.best_snr,
                "hops": self.hops, "min_hops": self.min_hops, "position": self.position,
                "heard": list(self.heard), "strongest": self.strongest(), "battery": self.battery,
                "voltage": self.voltage, "temperature": self.temperature, "public_key": self.public_key}


def _metres(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def _stem(path):
    name = Path(path).name
    for tail in (".wigle.csv", ".mesh.json.gz", ".lora.jsonl"):
        if name.endswith(tail):
            return name[:-len(tail)]
    return name


class Segment:
    """The packets and nodes of one stretch of listening, written as a mesh file and a packet log."""

    def __init__(self, logs, epoch, radios=()):
        self.logs = Path(logs)
        self.started = epoch
        self.stem = self._free_stem(epoch)
        self.drive = None                # the wardrive's WiGLE log, when this segment belongs to one
        self.mesh = mesh.Mesh()
        self.radios = list(radios)
        self.part = self.logs / ("%s%s.jsonl.part" % (PART_PREFIX, self.stem))
        self.journal = self.logs / ("%s%s.mesh.part" % (PART_PREFIX, self.stem))
        self.lines = 0
        self._out = None
        self._journaled = time.monotonic()

    def _free_stem(self, epoch):
        serial = 0
        while True:
            stem = _stem(wigle.log_filename(epoch, serial))
            names = (stem + ".wigle.csv", stem + ".mesh.json.gz", stem + ".lora.jsonl",
                     "%s%s.jsonl.part" % (PART_PREFIX, stem), "%s%s.mesh.part" % (PART_PREFIX, stem))
            if not any((self.logs / name).exists() for name in names):
                return stem
            serial += 1

    def final_stem(self):
        if self.drive is not None:
            stem = _stem(self.drive)
            if not (self.logs / (stem + ".mesh.json.gz")).exists() and \
                    not (self.logs / (stem + ".lora.jsonl")).exists():
                return stem
        return self.stem

    def write(self, record):
        if self._out is None:
            self.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._out = open(self.part, "a", encoding="utf-8")
            if self._out.tell() == 0:
                self._out.write(json.dumps({"rec": "header", "format": FORMAT, "app": _app(),
                                            "started": self.started, "radios": self.radios},
                                           separators=(",", ":")) + "\n")
        self._out.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")
        self._out.flush()
        self.lines += 1

    def note_radio(self, radio):
        entry = {k: radio.get(k) for k in ("kind", "label", "name", "port", "settings", "firmware")}
        if entry not in self.radios:
            self.radios.append(entry)

    def checkpoint(self, now, force=False):
        if not force and time.monotonic() - self._journaled < JOURNAL_SECONDS:
            return
        self._journaled = time.monotonic()
        if self._out is not None:
            try:
                os.fsync(self._out.fileno())
            except OSError:
                pass
        if self.mesh.changed and len(self.mesh):
            mesh.save_journal(self.journal, self.mesh, self.final_stem() + ".mesh.json.gz", now)

    def finish(self, now):
        """Write the mesh file and give the packet log its name. Returns the files written."""
        stem, done = self.final_stem(), []
        if self._out is not None:
            self._out.close()
            self._out = None
        listened = sorted({r.get("settings") for r in self.radios if r.get("settings")})
        if len(self.mesh) and mesh.write(self.logs / (stem + ".mesh.json.gz"), self.mesh, now, listened):
            done.append(self.logs / (stem + ".mesh.json.gz"))
        if self.part.exists():
            target = self.logs / (stem + ".lora.jsonl")
            os.replace(self.part, target)
            done.append(target)
        try:
            self.journal.unlink(missing_ok=True)
        except OSError:
            pass
        return done


def _app():
    from . import __version__
    return "Quartermaster Desktop %s" % __version__


def recover(logs):
    """Finish the segments a crash or a power cut left open. Returns the files written."""
    logs, done = Path(logs), []
    try:
        journals = sorted(logs.glob(PART_PREFIX + "*.mesh.part"))
        parts = sorted(logs.glob(PART_PREFIX + "*.jsonl.part"))
    except OSError:
        return done
    names = {}
    for journal in journals:
        stem = journal.name[len(PART_PREFIX):-len(".mesh.part")]
        try:
            data = json.loads(journal.read_text(encoding="utf-8"))
            name = data.get("name") if isinstance(data.get("name"), str) else ""
            final = _stem(name) if name.startswith("quartermaster_") and name.endswith(".mesh.json.gz") else stem
            names[stem] = final
            target = logs / (final + ".mesh.json.gz")
            if not target.exists() and isinstance(data.get("now"), (int, float)):
                if mesh.write(target, mesh.Mesh.restore(data), data["now"]):
                    done.append(target)
        except (OSError, ValueError, AttributeError, TypeError):
            faults.note("Finishing an earlier LoRa log")
        try:
            journal.unlink(missing_ok=True)
        except OSError:
            pass
    for part in parts:
        stem = part.name[len(PART_PREFIX):-len(".jsonl.part")]
        target = logs / (names.get(stem, stem) + ".lora.jsonl")
        if target.exists():
            target = logs / (stem + ".lora.jsonl")
        try:
            if target.exists():
                continue
            os.replace(part, target)
            done.append(target)
        except OSError:
            faults.note("Finishing an earlier LoRa log")
    return done


def read_packets(path, limit=None):
    """The packets of a .lora.jsonl log, for the log views: a list of dicts. Lines that are not packets are skipped."""
    out = []
    with open(path, encoding="utf-8", errors="replace") as source:
        for line in source:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("rec") == "packet":
                out.append(record)
                if limit and len(out) >= limit:
                    break
    return out


class Hub:
    """Every LoRa radio plugged in, what they hear, and the logs. One thread looks for radios and keeps the logs; each
    radio has a reader thread of its own."""

    def __init__(self, logs, gps=None, active_log=None, on_change=None, serial_factory=None,
                 sys_tty=hardware.SYS_TTY, dev=Path("/dev"), by_id=hardware.BY_ID, gps_source=None,
                 clock=time.time, threads=True, enabled=True, max_hdop=None):
        self.logs = Path(logs)
        self.gps = gps or (lambda: {"valid": False})
        self.active_log = active_log or (lambda: None)
        self.on_change = on_change or (lambda kind, name: None)
        self.factory = serial_factory
        self.sys_tty, self.dev, self.by_id = sys_tty, Path(dev), by_id
        self.gps_source = gps_source or (lambda: "auto")
        self.clock = clock
        self.threads = threads
        self.enabled = enabled
        self.max_hdop = max_hdop
        self.scanning = True          # look for radios; the demo has its own
        self.radios = {}              # real path: Radio
        self.nodes = {}               # (network, id): Node
        self.packets = deque(maxlen=PACKET_LIMIT)
        self.total = 0
        self.mqtt = 0
        self.segment = None
        self.written = []             # files finished this run
        self.error = ""
        self._seen = {}               # real path: first seen
        self._tries = {}              # real path: (count, next try)
        self._drive = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._scanned = 0.0

    # Life
    def start(self):
        try:
            self.written += recover(self.logs)
        except Exception:
            faults.note("Finishing an earlier LoRa log")
        if self.threads and self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="lora")
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None
        self._let_go_all()
        self.close_segment()

    def _let_go_all(self):
        for radio in list(self.radios.values()):
            radio.stop()
            self.lost(radio)

    def set_enabled(self, on):
        """Off lets go of every radio and closes the log; on looks for radios again at once."""
        self.enabled = bool(on)
        if not on:
            self._let_go_all()
            self.close_segment()
        else:
            self._tries.clear()
            self._scanned = 0.0

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                faults.note("LoRa")
            self._stop.wait(1.0)

    def tick(self):
        """Once a second: look for radios now and then, follow the wardrive and save the journal."""
        now = time.monotonic()
        if self.enabled and self.scanning and now - self._scanned >= SCAN_SECONDS:
            self._scanned = now
            self.scan()
        self._follow_drive()
        with self._lock:
            if self.segment is not None:
                try:
                    self.segment.checkpoint(self.clock())
                except OSError:
                    faults.note("Saving the LoRa journal")

    # Finding radios
    def _factory(self):
        if self.factory is None:
            try:
                import serial
            except ImportError:
                self.error = "pyserial is missing. Reinstall Quartermaster Desktop."
                return None
            self.factory = serial.Serial
        return self.factory

    def candidates(self):
        """USB serial ports a LoRa radio may be on: [(name, path to open, real path, usb id, product)]."""
        links = hardware.by_id_links(self.by_id)
        out = []
        for name in hardware.usb_serial_names(self.sys_tty):
            usb_id, product = _usb_info(name, self.sys_tty)
            if usb_id.split(":")[0] not in LORA_VIDS:
                continue
            real = os.path.realpath(str(self.dev / name))
            out.append((name, links.get(real, str(self.dev / name)), real, usb_id, product))
        return out

    def scan(self):
        found = self.candidates()
        present = {item[2] for item in found}
        now = time.monotonic()
        for real in list(self._seen):
            if real not in present:
                self._seen.pop(real, None)
                self._tries.pop(real, None)
        gps = self.gps_source()
        gps = os.path.realpath(gps) if isinstance(gps, str) and gps.startswith("/") else None
        for name, path, real, usb_id, product in found:
            self._seen.setdefault(real, now)
            if self._stop.is_set() or not self.enabled:
                return
            if real in self.radios or real == gps or now - self._seen[real] < SETTLE_SECONDS:
                continue
            if hardware.port_mark(real) in ("node", "gps", "dragon") or hardware.port_holder(real) is not None:
                continue
            count, after = self._tries.get(real, (0, 0.0))
            if count >= len(RETRIES) or now < after:
                continue
            if self._factory() is None:
                return
            if not self.probe(path, real, product):
                self._tries[real] = (count + 1, time.monotonic() + RETRIES[count])

    def probe(self, path, real, product=""):
        """Ask one port whether a Meshtastic or MeshCore radio is there. True when one is."""
        if not hardware.hold_port(real, "lora"):
            return False
        radio = None
        try:
            port = open_port(path, self.factory)
        except (OSError, ValueError):
            hardware.let_go_port(real, "lora")
            return False
        try:
            try:
                port.reset_input_buffer()
            except Exception:
                pass
            answer = MeshtasticRadio.probe(port)
            if answer is not None:
                nonce, frames, deframer = answer
                radio = MeshtasticRadio(path, real, port, self, product, frames, deframer, nonce)
            else:
                answer = MeshCoreRadio.probe(port)
                if answer is not None:
                    radio = MeshCoreRadio(path, real, port, self, product, *answer)
        except (OSError, ValueError):
            radio = None
        if radio is None:
            try:
                port.close()
            except Exception:
                pass
            hardware.let_go_port(real, "lora")
            return False
        hardware.mark_port(real, "lora")
        with self._lock:
            self.radios[real] = radio
            if self.segment is not None:
                self.segment.note_radio(radio.info())
        radio.start(self.threads)
        self.on_change("added", "LoRa %s on %s" % (radio.label, os.path.basename(real)))
        return True

    def lost(self, radio):
        """From a radio's thread, as it ends: unplugged, or stopped."""
        with self._lock:
            if self.radios.get(radio.real) is radio:
                del self.radios[radio.real]
        hardware.mark_port(radio.real, None)
        hardware.let_go_port(radio.real, "lora")
        self._tries.pop(radio.real, None)
        if radio.state == GONE:
            self.on_change("removed", "LoRa %s on %s" % (radio.label, os.path.basename(radio.real)))

    # What the radios say
    def _node(self, network, node_id):
        if network not in mesh.NETWORKS or not isinstance(node_id, str) or not node_id:
            return None
        key = (network, node_id)
        node = self.nodes.get(key)
        if node is None:
            if len(self.nodes) >= mesh.MAX_NODES:
                return None
            node = self.nodes[key] = Node(network, node_id)
        return node

    def known(self, radio, info):
        """A node from a radio's memory: names and positions, never counted as heard here."""
        if info.get("via_mqtt"):
            return
        with self._lock:
            node = self._node(info.get("network"), info.get("node"))
            if node is None:
                return
            node.radios.add(radio.real)
            when = info.get("last_heard")
            if when:
                node.known = max(node.known or 0, when)
            node.learn(info, when or self.clock())
            if node.min_hops is None and isinstance(info.get("hops"), int) and not node.live:
                node.hops = info["hops"]

    def _place(self, when):
        fix = self.gps() or {}
        if not wigle.usable(fix, when, self.max_hdop):
            return None
        accuracy = wigle.accuracy_m(fix)
        return fix["latitude"], fix["longitude"], accuracy if accuracy != "" else None

    def heard(self, radio, packet):
        """A packet heard over the air, from a radio's thread."""
        if packet.get("via_mqtt"):
            self.mqtt += 1
            return
        if packet.get("rssi") is None:
            return
        when = self.clock()
        place = self._place(when)
        record = {"rec": "packet", "t": round(when, 3), "network": packet["network"], "node": packet.get("node") or "",
                  "name": packet.get("name", ""), "short": packet.get("short", ""), "role": packet.get("role", ""),
                  "kind": packet.get("kind", "other"), "to": packet.get("to", ""), "channel": packet.get("channel"),
                  "rssi": packet["rssi"], "snr": packet.get("snr"), "hops": packet.get("hops"),
                  "lat": round(place[0], 7) if place else None, "lon": round(place[1], 7) if place else None,
                  "acc": place[2] if place else None, "radio": radio.kind}
        if packet.get("position"):
            record["node_lat"], record["node_lon"] = packet["position"]
        for key in ("battery", "voltage", "temperature", "length"):
            if packet.get(key) is not None:
                record[key] = packet[key]
        with self._lock:
            self.total += 1
            node = self._node(packet["network"], packet.get("node"))
            if node is not None:
                node.radios.add(radio.real)
                node.hear(packet, when, place)
                if not record["name"] and node.name:
                    record["name"] = node.name
            self.packets.append(record)
            if not self.enabled:
                return
            segment = self._segment(when)
            try:
                segment.write(record)
                if segment.lines >= SEGMENT_LINES:
                    self._rotate(when)
            except OSError:
                self.error = "Cannot write the LoRa log"
                faults.note("Writing the LoRa log")
            if node is not None:
                engine = {"network": packet["network"], "node": packet["node"], "hops": packet.get("hops"),
                          "via_mqtt": False, "name": node.name, "short_name": node.short, "role": node.role}
                if packet["network"] == MESHCORE and node.public_key:
                    engine["public_key"] = node.public_key
                if packet.get("position"):
                    engine["position"] = packet["position"]
                segment.mesh.hear(engine, packet["rssi"], packet.get("snr") or 0.0, when, place)

    # Logs
    def _segment(self, when):
        if self.segment is None:
            self.segment = Segment(self.logs, when, [r.info() for r in self.radios.values()])
            self.segment.drive = self._drive
        return self.segment

    def _rotate(self, when):
        self.close_segment()
        self._segment(when)

    def close_segment(self):
        with self._lock:
            segment, self.segment = self.segment, None
            if segment is None:
                return []
            try:
                done = segment.finish(self.clock())
            except OSError:
                faults.note("Writing the LoRa log")
                return []
            self.written += done
            return done

    def _follow_drive(self):
        """A wardrive's start or stop ends the segment, so that each drive has its own LoRa logs with its name."""
        log = self.active_log()
        log = str(log) if log else None
        if log == self._drive:
            return
        with self._lock:
            segment = self.segment
            if segment is not None:
                if segment.lines or len(segment.mesh):
                    self.close_segment()
                else:
                    segment.drive = log
            self._drive = log

    # What the page reads
    def status(self):
        with self._lock:
            radios = [radio.info() for radio in self.radios.values()]
            live = sum(1 for n in self.nodes.values() if n.live)
            placed = sum(1 for n in self.nodes.values() if n.position is not None)
            segment = self.segment
            return {"enabled": self.enabled, "radios": radios, "nodes": len(self.nodes), "live": live,
                    "placed": placed, "packets": self.total, "mqtt": self.mqtt, "error": self.error,
                    "logging": segment.final_stem() if segment is not None else "",
                    "lines": segment.lines if segment is not None else 0}

    def rows(self):
        with self._lock:
            return [node.row() for node in self.nodes.values()]

    def node(self, key):
        with self._lock:
            node = self.nodes.get(tuple(key))
            return node.row() if node is not None else None

    def recent(self, limit=400):
        with self._lock:
            return list(self.packets)[-limit:][::-1]


class DemoLora:
    """A made-up town mesh for the demo and the pictures: nodes around the demo streets, heard as the car passes."""

    NAMES = (("Water Tower", "WTR", "ROUTER"), ("Hilltop Relay", "HILL", "ROUTER"), ("Sam's T-Echo", "SAM", "CLIENT"),
             ("Library Roof", "LIB", "ROUTER_LATE"), ("Bike Tracker", "BIKE", "TRACKER"), ("KD8QM Base", "KD8", "CLIENT"),
             ("Garden Sensor", "GRDN", "SENSOR"), ("Fire Stn 4", "FS4", "ROUTER"), ("Corner Cafe", "CAFE", "CLIENT"),
             ("Ridge Repeater", "", "REPEATER"), ("North Room", "", "ROOM_SERVER"), ("Jo's Companion", "", "COMPANION"))

    def __init__(self, hub, gps, seed=7):
        rnd = random.Random(seed)
        self.hub, self.gps = hub, gps
        lats = [p[0] for p in gps.path]
        lons = [p[1] for p in gps.path]
        self.nodes = []
        for i, (name, short, role) in enumerate(self.NAMES):
            network = MESHCORE if not short else MESHTASTIC
            node_id = "%016x" % rnd.getrandbits(64) if network == MESHCORE else "%08x" % rnd.getrandbits(32)
            lat = rnd.uniform(min(lats) - 0.004, max(lats) + 0.004)
            lon = rnd.uniform(min(lons) - 0.005, max(lons) + 0.005)
            shares = rnd.random() > 0.25
            self.nodes.append({"network": network, "node": node_id, "name": name, "short": short, "role": role,
                               "at": (lat, lon), "shares": shares, "power": rnd.uniform(-58, -40)})
        self.radio = Radio("/dev/demo", "/dev/ttyACM9", None, hub, "Heltec V3 (demo)")
        self.radio.kind = MESHTASTIC
        self.radio.state, self.radio.settings, self.radio.transmit = LISTENING, "US · LongFast", False
        self.radio.model = "Heltec V3 (demo)"
        hub.radios[self.radio.real] = self.radio
        self._stop = threading.Event()
        self._rnd = rnd
        for node in self.nodes[:3]:
            info = dict(node, last_heard=time.time() - 3600)
            if node["shares"]:
                info["position"] = node["at"]
            hub.known(self.radio, info)

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="demo-lora").start()

    def stop(self):
        self._stop.set()

    def step(self):
        (lat, lon), _ = self.gps.where()
        for node in self.nodes:
            d = _metres((lat, lon), node["at"])
            if d > 900 or self._rnd.random() > 0.35:
                continue
            rssi = round(node["power"] - 24 * math.log10(max(d, 1.0)) + self._rnd.uniform(-4, 4))
            if rssi < -128:
                continue
            kind = self._rnd.choice(("nodeinfo", "position", "telemetry", "text", "routing"))
            if node["network"] == MESHCORE:
                kind = self._rnd.choice(("advert", "group_text", "ack", "path"))
            packet = {"network": node["network"], "node": node["node"], "kind": kind, "to": "broadcast",
                      "channel": 0, "rssi": float(rssi), "snr": round(max(-20.0, min(12.0, (rssi + 115) / 4.0)), 2),
                      "hops": self._rnd.choice((0, 0, 1, 2)), "via_mqtt": False, "name": node["name"],
                      "short": node["short"], "role": node["role"]}
            if node["network"] == MESHCORE and kind == "advert":
                packet["public_key"] = node["node"] + "00" * 24
            if node["shares"] and kind in ("position", "advert"):
                packet["position"] = node["at"]
            if kind == "telemetry":
                packet.update(battery=self._rnd.randint(30, 100), voltage=round(self._rnd.uniform(3.6, 4.2), 2))
            self.radio.packets += 1
            self.hub.heard(self.radio, packet)

    def _run(self):
        while not self._stop.wait(1.5):
            self.step()
