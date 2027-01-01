"""LoRa radios: a Meshtastic or MeshCore node plugged into the computer is found by itself, listened to, put on the
map and logged, and you can message over it. No Qt here.

What is found
    Any USB serial port of a maker LoRa boards use (nRF52, ESP32, RP2040 and the USB bridges on them) is asked, once
    it is free, whether a Meshtastic node (its serial API) or a MeshCore companion radio (its USB protocol) is there.
    A port that a Quartermaster node, a GPS or a Dragon Detector answered on is never asked, and a port the GPS or the
    node hub holds is left alone until they let go of it. Any other USB serial port can be asked from the Radio tab.

    A LoRa stick that is a USB-to-SPI bridge (a CH341 in SPI mode: the Elecrow MeshStick, the MeshToad, the Glytch
    Mesh Mod, the RAK19714) is not a serial port and has no firmware of its own. Meshtastic's Linux service,
    meshtasticd, runs it, and Quartermaster talks to that service over its API port (TCP 4403), the same protocol as
    over USB. Such a stick is found on the USB bus, and the Radio tab sets meshtasticd up for it when it is missing.

Listening, and sending only when you do
    Quartermaster asks the radio what it knows and what it hears. It sends over the air only when you send a message
    from the Messages tab, and changes the radio's settings only when you apply new ones on the Radio tab. The radio
    keeps doing what its own settings say: a Meshtastic node announces itself now and then unless it is set to
    CLIENT_MUTE or its transmit is off. The Radio tab says which.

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
    written to these logs (they are uploaded): only that a text was sent. Your conversations are kept apart, in
    lora-messages.json beside the settings, readable by you only, and never uploaded.
"""

from collections import Counter, deque
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

from quartermaster import faults, hardware, mesh, meshpackets, wigle

from . import lorapipe, meshdecode
from .meshdecode import loratap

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
ROLL_SECONDS = 3600.0         # without a wardrive, what was heard becomes a file to upload every hour
GONE_AFTER = 3600.0

# Makers of the USB parts LoRa boards use: Adafruit/nRF52 bootloaders (RAK4631, T-Echo, many DIY), Seeed (T1000-E,
# Wio Tracker), Espressif's own USB (Station G2, Heltec V3/V4, T-Deck, T3-S3), Nordic, Raspberry Pi RP2040, and
# the CP210x and CH34x bridges of the older ESP32 boards (Heltec V2/V3, T-Beam, T-LoRa).
GPS_NAME = re.compile(r"gps|gnss|u-blox|quectel|lc29|nmea", re.I)   # a USB product name that says GPS
LORA_VIDS = frozenset({"239a", "2886", "303a", "1915", "2e8a", "10c4", "1a86", "1209"})

MESHTASTIC, MESHCORE, LORAPIPE = "meshtastic", "meshcore", "lorapipe"
NETWORK_NAMES = {MESHTASTIC: "Meshtastic", MESHCORE: "MeshCore", LORAPIPE: "LoRaPipe"}

# Meshtastic's protobufs (mesh.proto, portnums.proto, config.proto, telemetry.proto): the fields read here.
PORTS = {1: "text", 3: "position", 4: "nodeinfo", 5: "routing", 6: "admin", 7: "text", 8: "waypoint", 10: "detection",
         11: "alert", 32: "reply", 34: "paxcounter", 64: "serial", 65: "store_forward", 66: "range_test",
         67: "telemetry", 70: "traceroute", 71: "neighbors", 73: "map_report"}
REGIONS = {0: "Unset", 1: "US", 2: "EU 433", 3: "EU 868", 4: "China", 5: "Japan", 6: "Australia / NZ 915",
           7: "Korea", 8: "Taiwan", 9: "Russia", 10: "India", 11: "New Zealand 865", 12: "Thailand", 13: "2.4 GHz",
           14: "Ukraine 433", 15: "Ukraine 868", 16: "Malaysia 433", 17: "Malaysia 919", 18: "Singapore 923",
           19: "Philippines 433", 20: "Philippines 868", 21: "Philippines 915", 22: "Australia / NZ 433",
           23: "Kazakhstan 433", 24: "Kazakhstan 863", 25: "Nepal 865", 26: "Brazil 902"}
PRESETS = {0: "LongFast", 1: "LongSlow", 2: "VeryLongSlow", 3: "MediumSlow", 4: "MediumFast", 5: "ShortSlow",
           6: "ShortFast", 7: "LongModerate", 8: "ShortTurbo", 9: "LongTurbo", 10: "LiteFast", 11: "LiteSlow",
           12: "NarrowFast", 13: "NarrowSlow", 14: "TinyFast", 15: "TinySlow", 16: "MediumTurbo"}
# The presets offered on the Radio tab, longest reach first, with what each is for.
PRESET_CHOICES = ((0, "LongFast", "The default. Most meshes use it."),
                  (9, "LongTurbo", "Long reach, twice as fast as LongFast, on a wider channel (firmware 2.7+)."),
                  (7, "LongModerate", "Further than LongFast, slower."),
                  (1, "LongSlow", "Furthest reach, slowest."),
                  (4, "MediumFast", "Busy city meshes: shorter reach, much faster."),
                  (3, "MediumSlow", "Between Medium and Long."),
                  (6, "ShortFast", "Short reach, fast."),
                  (5, "ShortSlow", "Short reach."),
                  (8, "ShortTurbo", "Shortest reach, fastest, widest channel. Not allowed in every region."))
HW_MODELS = {1: "T-LoRa V2", 2: "T-LoRa V1", 3: "T-LoRa V2 1 1P6", 4: "LILYGO T-Beam", 5: "Heltec V2 0",
             6: "T-Beam V0P7", 7: "LILYGO T-Echo", 8: "T-LoRa V1 1P3", 9: "RAK WisBlock 4631", 10: "Heltec V2 1",
             11: "Heltec V1", 12: "LILYGO T-Beam S3", 13: "RAK11200", 14: "Nano G1", 15: "T-LoRa V2 1 1P8",
             16: "LILYGO T3-S3", 17: "Nano G1 Explorer", 18: "Nano G2 Ultra", 19: "Lora Type", 20: "Wiphone",
             21: "Wio Wm1110", 22: "RAK2560", 23: "Heltec Hru 3601", 24: "Heltec Wireless Bridge", 25: "Station G1",
             26: "RAK11310", 27: "Makerfabs Tracker", 29: "Canaryone", 30: "Rp2040 Lora",
             31: "Station G2", 32: "Lora Relay V1", 33: "T Echo Plus", 34: "Ppr", 35: "Genieblocks",
             37: "Linux (meshtasticd)", 40: "nRF52840 Pca10059", 41: "Dr Dev", 42: "M5Stack", 43: "Heltec V3",
             44: "Heltec Wsl V3", 45: "Betafpv 2400 Tx", 46: "Betafpv 900 Nano Tx", 47: "Raspberry Pi Pico",
             48: "Heltec Wireless Tracker", 49: "Heltec Wireless Paper", 50: "LILYGO T-Deck", 51: "T Watch S3",
             52: "Picomputer S3", 53: "Heltec Ht62", 54: "Ebyte ESP32 S3", 55: "ESP32 S3 Pico", 56: "Chatter 2",
             57: "Heltec Wireless Paper V1 0", 58: "Heltec Wireless Tracker V1 0", 59: "Unphone", 60: "Td Lorac",
             61: "Cdebyte Eora S3", 62: "Twc Mesh V4", 63: "nRF52 Promicro Diy", 64: "Radiomaster 900 Bandit Nano",
             65: "Heltec Capsule Sensor V3", 66: "Heltec Vision Master T190", 67: "Heltec Vision Master E213",
             68: "Heltec Vision Master E290", 69: "Heltec T114", 70: "SenseCAP Indicator", 71: "SenseCAP T1000-E",
             72: "RAK3172", 73: "Wio E5", 74: "Radiomaster 900 Bandit", 75: "Me25Ls01 4Y10Td",
             76: "Rp2040 Feather Rfm95", 77: "M5Stack Corebasic", 78: "M5Stack Core2", 79: "Raspberry Pi Pico2",
             80: "M5Stack Cores3", 81: "Seeed XIAO ESP32S3", 82: "Ms24Sf1", 83: "T-LoRa C6", 84: "WisMesh Tap",
             85: "Routastic", 86: "Mesh Tab", 87: "Meshlink", 88: "Xiao nRF52 Kit", 89: "Elecrow ThinkNode M1",
             90: "Elecrow ThinkNode M2", 91: "T Eth Elite", 92: "Heltec Sensor Hub", 93: "Muzi Base",
             94: "Heltec Mesh Pocket", 95: "Seeed Solar Node", 96: "Nomadstar Meteor Pro", 97: "Elecrow CrowPanel",
             98: "Link 32", 99: "Seeed Wio Tracker L1", 100: "Seeed Wio Tracker L1 Eink", 101: "Muzi R1 Neo",
             102: "T Deck Pro", 103: "LILYGO T-LoRa Pager", 105: "WisMesh Tag",
             106: "RAK3312", 107: "Elecrow ThinkNode M5", 108: "Heltec Mesh Solar", 109: "T Echo Lite",
             110: "Heltec V4", 111: "M5Stack C6L", 112: "M5Stack Cardputer Adv", 113: "Heltec Wireless Tracker V2",
             114: "T Watch Ultra", 115: "Elecrow ThinkNode M3", 116: "WisMesh Tap V2", 117: "RAK3401",
             118: "RAK6421", 119: "Elecrow ThinkNode M4", 120: "Elecrow ThinkNode M6", 121: "Elecrow MeshStick",
             122: "T-Beam 1 Watt", 123: "T5 S3 Epaper Pro", 124: "T-Beam Bpf", 125: "Mini Epaper S3",
             126: "Tdisplay S3 Pro", 127: "Heltec Mesh Node T096", 128: "Mesh Tracker X1",
             129: "Elecrow ThinkNode M7", 130: "Elecrow ThinkNode M8", 131: "Elecrow ThinkNode M9",
             132: "Heltec V4 R8", 133: "Heltec Mesh Node T1", 134: "Station G3", 135: "T Impulse Plus",
             136: "T Echo Card", 137: "Seeed Wio Tracker L2", 138: "Elecrow CrowPanel P4", 139: "Heltec Mesh Tower V2",
             140: "Meshnology W10", 141: "Heltec Rc32", 142: "Heltec Rc52", 143: "Heltec Rcc6",
             144: "Seeed Wio Tracker L1 Pro 1W", 145: "Meshnology W12", 146: "Meshpager X2", 147: "T Connect Pro",
             148: "Axiometa Genesis Mini", 149: "Makerfabs Nomad Terminal", 150: "Thinknode Mx", 151: "Nodara",
             152: "Heltec Mesh Pocket V2", 153: "Meshnology W15", 154: "M5Stack Solar Node"}
TEXT_PORT, ROUTING_PORT, ADMIN_PORT = 1, 5, 6
BROADCAST = 0xFFFFFFFF
MT_TEXT_BYTES = 200            # what the Meshtastic apps allow in one message
ROUTING_ERRORS = {1: "no route to it", 2: "it refused", 3: "timed out", 4: "the radio has no way to send",
                  5: "no one answered", 6: "the radio has no such channel", 7: "too long", 8: "no answer",
                  9: "the region's duty cycle limit is reached; wait a while", 32: "the radio refused it",
                  33: "not allowed", 34: "encryption failed", 35: "the node's key is not known yet",
                  38: "sent too fast; wait a little", 39: "the node's key is not known yet"}
SPECIAL_NONCES = (69420, 69421)

# MeshCore's companion protocol (examples/companion_radio/MyMesh.cpp): the commands sent and the replies read.
MC_APP_START, MC_SEND_TXT, MC_SEND_CHANNEL_TXT, MC_GET_CONTACTS = 1, 2, 3, 4
MC_SYNC_NEXT, MC_SET_RADIO, MC_DEVICE_QUERY, MC_GET_CHANNEL = 10, 11, 22, 31
MC_SEND_ADVERT, MC_SET_NAME, MC_ADD_CONTACT, MC_SET_CHANNEL = 7, 8, 9, 32
MC_OK, MC_ERR, MC_CONTACTS_START, MC_CONTACT, MC_END_CONTACTS, MC_SELF_INFO, MC_SENT = 0, 1, 2, 3, 4, 5, 6
MC_CONTACT_MSG, MC_CHANNEL_MSG, MC_NO_MORE, MC_DEVICE_INFO = 7, 8, 10, 13
MC_CONTACT_MSG3, MC_CHANNEL_MSG3, MC_CHANNEL_INFO = 16, 17, 18
MC_PUSH_ADVERT, MC_PUSH_CONFIRMED, MC_PUSH_WAITING, MC_PUSH_RX_LOG, MC_PUSH_NEW_ADVERT = 0x80, 0x82, 0x83, 0x88, 0x8A
MC_KINDS = {0: "request", 1: "response", 2: "text", 3: "ack", 4: "advert", 5: "group_text", 6: "group_data",
            7: "request", 8: "path", 9: "trace", 10: "multipart", 15: "other"}
MC_ROLES = meshpackets.MESHCORE_ROLES
MC_ERRORS = {1: "the radio does not know that command", 2: "the radio does not have that contact or channel",
             3: "the radio's send queue is full", 4: "the radio is busy", 6: "the radio refused those values"}
MC_TEXT_BYTES = 160            # MAX_TEXT_LEN; a channel message also carries "<your name>: "
# Asking commands: none of them transmits. They ask the radio what it is, knows, hears and has been sent.
MC_SAFE = frozenset({MC_APP_START, MC_GET_CONTACTS, MC_DEVICE_QUERY, MC_SYNC_NEXT, MC_GET_CHANNEL})
# Sent only when you send a message or apply radio settings yourself, on the Messages or Radio tab.
MC_YOURS = frozenset({MC_SEND_TXT, MC_SEND_CHANNEL_TXT, MC_SET_RADIO, MC_SEND_ADVERT, MC_SET_NAME, MC_ADD_CONTACT,
                      MC_SET_CHANNEL})
MT_LONG_NAME_BYTES, MT_SHORT_NAME_BYTES, MT_CHANNEL_NAME_BYTES = 39, 4, 11
MC_NAME_BYTES, MC_CHANNEL_NAME_BYTES = 31, 31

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


def _dec_varint(data, i):
    value = shift = 0
    while True:
        if i >= len(data) or shift > 63:
            raise ValueError("varint")
        byte = data[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, i
        shift += 7


def _ev(n, value):
    """A varint field."""
    return _enc_varint(n << 3) + _enc_varint(value & 0xFFFFFFFFFFFFFFFF)


def _eb(n, data):
    """A length-delimited field: bytes, a string or a message."""
    return _enc_varint(n << 3 | 2) + _enc_varint(len(data)) + bytes(data)


def _ef(n, value):
    """A fixed32 field."""
    return _enc_varint(n << 3 | 5) + struct.pack("<I", value & 0xFFFFFFFF)


def _items(data):
    """[(field, encoded bytes)] of a protobuf message, every field in order, repeats and unknown fields too: a message
    written back with a few fields changed keeps everything else it held."""
    data, out, i = bytes(data), [], 0
    while i < len(data):
        start = i
        key, i = _dec_varint(data, i)
        n, wire = key >> 3, key & 7
        if wire == 0:
            _, i = _dec_varint(data, i)
        elif wire == 1:
            i += 8
        elif wire == 2:
            size, i = _dec_varint(data, i)
            i += size
        elif wire == 5:
            i += 4
        else:
            raise ValueError("wire type %d" % wire)
        if n == 0 or i > len(data):
            raise ValueError("truncated")
        out.append((n, data[start:i]))
    return out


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
        # Everything else the packet says (every telemetry kind, traceroutes, neighbours, map reports, waypoints),
        # read the way LORA Tunnel reads it, for the packet inspector and the node's details.
        extra = meshdecode.data_details(decoded, source, dest)
        if extra:
            richer = meshdecode.packet_of(dict(extra, protocol=MESHTASTIC, decode_status="decoded",
                                               source_id="!%08x" % source,
                                               destination_id="!%08x" % (0xFFFFFFFF if dest is None else dest),
                                               hop_start=hop_start, hop_limit=hop_limit), out["rssi"], out["snr"],
                                          HW_MODELS)
            for key in ("details", "telemetry", "neighbors", "firmware_version", "region", "modem_preset",
                        "packet_id"):
                if richer.get(key) and key not in out:
                    out[key] = richer[key]
            if extra.get("node_position") and "position" not in out and richer.get("position"):
                out["position"] = richer["position"]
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
    use_preset = bool(_uint(f, 1))
    return {"region": REGIONS.get(region, "Region %d" % region),
            "preset": PRESETS.get(preset, "Preset %d" % preset) if use_preset else "Custom",
            "transmit": bool(_uint(f, 9)), "region_code": region, "preset_code": preset if use_preset else None,
            "hop_limit": _uint(f, 8) or 3, "tx_power": _int(f, 10) or 0, "raw": bytes(lora)}


def meshtastic_channel(body):
    """One of the radio's channels: {"index", "name", "role", "key"} (role 1 primary, 2 secondary; key the AES key in
    full, b"" for none), None when disabled. The key stays in memory: it decodes raw frames and is never logged."""
    f = _pb(body)
    index, role = _uint(f, 1) or 0, _uint(f, 3) or 0
    if role not in (1, 2) or not 0 <= index < 8:
        return None
    settings = _pb(_raw(f, 2))
    out = {"index": index, "name": _str(settings, 3, 12), "role": role}
    psk = _raw(settings, 2)
    try:
        out["key"] = meshdecode.decode._key_bytes(bytes(psk or b""), MESHTASTIC) if psk else b""
    except ValueError:
        pass
    return out


def meshtastic_inbound(body):
    """What a MeshPacket says to you: ("text", from, to, channel, text, id), ("routing", from, request id, error), or
    None. Routing is read even from your own radio: that is how it says a message went out."""
    f = _pb(body)
    data = _pb(_raw(f, 4))
    if not data:
        return None
    source, dest = _fixed(f, 1, "<I") or 0, _fixed(f, 2, "<I")
    port = _uint(data, 1) or 0
    if port == TEXT_PORT:
        raw = _raw(data, 2) or b""
        text = raw.decode("utf-8", errors="replace")
        text = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
        if not text or not source:
            return None
        return ("text", source, BROADCAST if dest is None else dest, _uint(f, 3) or 0, text[:400],
                _fixed(f, 6, "<I") or 0)
    if port == ROUTING_PORT:
        request = _fixed(data, 6, "<I")
        if not request:
            return None
        return ("routing", source, request, _uint(_pb(_raw(data, 2)), 3) or 0)
    return None


def text_packet(text, dest, channel, packet_id, hop_limit=3):
    """ToRadio with one text message, as the Meshtastic apps send it: with an ack wanted, so that the radio says
    when it got through."""
    data = _ev(1, TEXT_PORT) + _eb(2, text.encode("utf-8"))
    body = _ef(2, dest) + (_ev(3, channel) if channel else b"") + _eb(4, data) + _ef(6, packet_id) + \
        _ev(9, max(1, min(7, hop_limit))) + _ev(10, 1)
    return frame_meshtastic(_eb(1, body))


def lora_admin_packet(raw_lora, own, packet_id, region=None, preset=None, transmit=None):
    """ToRadio with an AdminMessage set_config for the radio itself (a local client is trusted without a session
    key). Every other LoRa setting the radio had is kept as it was."""
    drop, extra = set(), b""
    if preset is not None:
        drop |= {1, 2}
        extra += _ev(1, 1) + _ev(2, preset)
    if region is not None:
        drop.add(7)
        extra += _ev(7, region)
    if transmit is not None:
        drop.add(9)
        extra += _ev(9, 1 if transmit else 0)
    lora = b"".join(raw for n, raw in _items(raw_lora) if n not in drop) + extra
    admin = _eb(34, _eb(6, lora))
    data = _ev(1, ADMIN_PORT) + _eb(2, admin)
    body = _ef(2, own) + _eb(4, data) + _ef(6, packet_id)
    return frame_meshtastic(_eb(1, body))


def admin_packet(admin, own, packet_id):
    """ToRadio with an AdminMessage for the radio itself."""
    data = _ev(1, ADMIN_PORT) + _eb(2, admin)
    return frame_meshtastic(_eb(1, _ef(2, own) + _eb(4, data) + _ef(6, packet_id)))


def owner_admin(user_raw, own, long_name, short_name):
    """AdminMessage set_owner: your long and short name. Every other field of your User (licensed, role, key) is kept
    as the radio gave it, so that nothing else changes."""
    keep = b"".join(raw for n, raw in _items(user_raw or b"") if n not in (1, 2, 3))
    user = _eb(1, ("!%08x" % own).encode()) + _eb(2, long_name.encode("utf-8")) + \
        _eb(3, short_name.encode("utf-8")) + keep
    return _eb(32, user)


def channel_admin(index, name, key, role):
    """AdminMessage set_channel: a channel slot with its name and key (role 2 secondary, 0 to delete it)."""
    settings = _eb(2, key) + (_eb(3, name.encode("utf-8")) if name else b"")
    return _eb(33, _ev(1, index) + (_eb(2, settings) if role else b"") + _ev(3, role))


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


def frame_meshcore(payload, yours=False):
    """A command for a companion radio. Only asking commands, unless yours: a message or settings you chose to send."""
    allowed = MC_SAFE | MC_YOURS if yours else MC_SAFE
    if not payload or payload[0] not in allowed:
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
        out["public_key"] = bytes(data[4:36]).hex()
        out["tx_power"] = struct.unpack("<b", data[2:3])[0]
    if len(data) >= 58:
        freq, bw = struct.unpack("<II", data[48:56])
        sf, cr = data[56], data[57]
        if 100000 <= freq <= 2500000 and 7000 <= bw <= 500000 and 5 <= sf <= 12:
            out["settings"] = "%.3f MHz · %g kHz · SF%d · CR4/%d" % (freq / 1000.0, bw / 1000.0, sf, cr)
            out["radio"] = {"freq": freq / 1000.0, "bw": bw / 1000.0, "sf": sf, "cr": cr}
        name = _cstr(data[58:], 32)
        if name:
            out["name"] = name
    return out


def meshcore_message(data):
    """A message the companion radio kept for you (CONTACT_MSG_RECV or CHANNEL_MSG_RECV, before and from v3):
    {"kind": "direct" or "channel", "who" (6-byte key prefix, hex) or "channel", "name", "text", "hops", "snr"}."""
    code, i, snr = data[0], 1, None
    if code in (MC_CONTACT_MSG3, MC_CHANNEL_MSG3):
        if len(data) < 4:
            return None
        snr, i = struct.unpack("<b", data[1:2])[0] / 4.0, 4
    try:
        if code in (MC_CONTACT_MSG, MC_CONTACT_MSG3):
            who = bytes(data[i:i + 6]).hex()
            path, kind = data[i + 6], data[i + 7]
            i += 12
            if kind == 2:
                i += 4                 # signed: the author's key prefix comes first
            elif kind != 0:
                return None            # a command or its reply, not a chat message
            out = {"kind": "direct", "who": who, "name": ""}
        elif code in (MC_CHANNEL_MSG, MC_CHANNEL_MSG3):
            channel, path, kind = data[i], data[i + 1], data[i + 2]
            i += 7
            if kind != 0:
                return None
            out = {"kind": "channel", "channel": channel, "name": ""}
        else:
            return None
    except IndexError:
        return None
    text = bytes(data[i:]).split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    text = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
    if out["kind"] == "channel" and ": " in text:
        name, _, rest = text.partition(": ")      # "<sender>: <message>"
        if 0 < len(name) <= 32:
            out["name"], text = name.strip(), rest
    if not text:
        return None
    out.update(text=text[:400], hops=None if path == 0xFF else path, snr=snr)
    return out


def meshcore_channel(data):
    """A channel the companion radio has (RESP_CODE_CHANNEL_INFO): {"index", "name"}, None for an empty slot."""
    if len(data) < 34:
        return None
    name = _cstr(data[2:34], 32)
    secret = bytes(data[34:50])
    if not name and not any(secret):
        return None
    return {"index": data[1], "name": name or "Channel %d" % data[1], "key": secret}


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


# USB-to-SPI LoRa sticks: a CH341 in SPI mode, run by meshtasticd (its bin/config.d/lora-usb-*.yaml files)
SPI_STICK_IDS = frozenset({"1a86:5512"})
SPI_STICKS = (("MESHSTICK", "Elecrow MeshStick", "lora-usb-meshstick-1262.yaml"),
              ("MESHTOAD", "MeshToad", "lora-usb-meshtoad-e22.yaml"),
              ("GLYTCH", "Glytch Mesh Mod", "lora-usb-meshtoad-e22.yaml"),
              ("RAK19714", "RAK19714", "lora-usb-rak19714.yaml"),
              ("FRAMETASTIC", "FrameTastic", "lora-usb-frametastic-1262.yaml"),
              ("PIGGY", "PiggyStick", "lora-piggystick-lr1121.yaml"))
DAEMON = "127.0.0.1:4403"       # meshtasticd's API port
DAEMON_SECONDS = 6.0            # how often to look for meshtasticd while a stick is plugged in
DAEMON_IDLE_SECONDS = 30.0      # and otherwise
DROP_RESET_SECONDS = 120.0      # a meshtasticd connection that lasted this long was not fought over
DROP_MAX_SECONDS = 120.0        # the longest wait before connecting to meshtasticd again
SYS_USB = Path("/sys/bus/usb/devices")
WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"


def host_platform():
    return "windows" if WINDOWS else "macos" if MACOS else "linux"


def _stick_label(product, maker=""):
    words = (product + " " + maker).upper().replace(" ", "")
    for key, label, config in SPI_STICKS:
        if key in words:
            return label, config
    return "", ""


def spi_sticks(sys_usb=SYS_USB):
    """The USB-to-SPI LoRa sticks plugged in: [{"usb_id", "product", "label", "config", "serial"}]."""
    if WINDOWS and Path(sys_usb) == SYS_USB:
        from quartermaster import winsdr
        out = []
        for device in winsdr.usb_devices():
            if device.get("usb_id", "").lower() not in SPI_STICK_IDS:
                continue
            product = device.get("label") or ""
            label, config = _stick_label(product)
            out.append({"usb_id": device["usb_id"].lower(), "product": product,
                        "label": label or product or "USB LoRa stick (CH341)", "config": config,
                        "serial": device.get("serial", ""), "known": bool(label),
                        "port": device.get("port", ""), "driver": device.get("driver", ""),
                        "problem": device.get("problem", -1), "ready": bool(device.get("ready")),
                        "location": device.get("location", ""), "platform": "windows"})
        return out
    read = getattr(hardware, "_read", lambda path: "")
    out = []
    try:
        entries = sorted(os.listdir(sys_usb))
    except OSError:
        return out
    for name in entries:
        node = Path(sys_usb) / name
        usb_id = "%s:%s" % (read(node / "idVendor").lower(), read(node / "idProduct").lower())
        if usb_id not in SPI_STICK_IDS:
            continue
        product = read(node / "product")
        maker = read(node / "manufacturer")
        label, config = _stick_label(product, maker)
        out.append({"usb_id": usb_id, "product": product, "label": label or product or "USB LoRa stick (CH341)",
                    "config": config, "serial": read(node / "serial"), "known": bool(label)})
    return out


def meshtasticd_installed(which=shutil.which):
    if WINDOWS:
        return None  # A WSL service is not a native Windows executable.
    paths = ("/opt/homebrew/bin/meshtasticd", "/usr/local/bin/meshtasticd") if MACOS else (
        "/usr/bin/meshtasticd", "/usr/sbin/meshtasticd")
    return bool(which("meshtasticd") or any(os.path.isfile(p) for p in paths))


def meshtasticd_running(runner=subprocess.run):
    """True or False from systemd, None when it cannot say."""
    if WINDOWS or MACOS:
        return None
    try:
        done = runner(["systemctl", "is-active", "meshtasticd"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() == "active"


def mac_serial_ports():
    """Descriptor-only IOKit enumeration through pySerial; never open a port."""
    try:
        from serial.tools import list_ports
        result = []
        for port in sorted(list_ports.comports()):
            path = str(port.device)
            # pySerial normally returns callout devices. Avoid probing both the
            # callout and tty aliases, or Bluetooth's virtual serial endpoint.
            if not path.startswith("/dev/cu.") or "bluetooth" in path.lower():
                continue
            maker, product = getattr(port, "manufacturer", None) or "", getattr(port, "product", None) or ""
            result.append({"path": path, "name": path.rsplit("/", 1)[-1], "real": hardware.serial_key(path),
                           "usb_id": "%04x:%04x" % (port.vid, port.pid)
                           if port.vid is not None and port.pid is not None else "",
                           "label": " ".join(x for x in (maker, product) if x) or port.description or "Serial port",
                           "adsbee": hardware.adsbee_descriptor(maker, product)})
        return result
    except (ImportError, OSError):
        return []


class TcpPort:
    """A companion API port, read and written like a serial port: the same frames as over USB."""

    in_waiting = 4096

    def __init__(self, host, port, timeout=1.5):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(0.1)

    def read(self, size=1):
        try:
            data = self.sock.recv(max(1, size))
        except socket.timeout:
            return b""
        if not data:
            raise OSError("The companion host closed the connection")
        return data

    def write(self, data):
        self.sock.sendall(data)
        return len(data)

    def reset_input_buffer(self):
        pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _endpoint(text):
    """Explicit companion protocol and address; an unqualified host remains Meshtastic."""
    if not isinstance(text, str):
        return None
    text = (text or "").strip()
    kind = MESHTASTIC
    receive_only = text.startswith("meshcore-listen://")
    if receive_only:
        kind, text = MESHCORE, text[len("meshcore-listen://"):]
    elif text.startswith("meshcore://"):
        kind, text = MESHCORE, text[len("meshcore://"):]
    elif text.startswith("meshtastic://"):
        text = text[len("meshtastic://"):]
    elif text.startswith("tcp:"):
        text = text[4:]
    if "://" in text or any(c in text for c in "/?#@"):
        return None
    default = "5000" if kind == MESHCORE else "4403"
    if text.startswith("["):
        end = text.find("]")
        if end < 0 or (text[end + 1:] and not text[end + 1:].startswith(":")):
            return None
        host, port = text[1:end], text[end + 2:] if text[end + 1:] else default
    else:
        if text.count(":") > 1:
            return None  # IPv6 must use brackets so an explicit port is unambiguous.
        host, separator, port = text.partition(":")
        if not separator:
            port = default
    try:
        port = int(port)
    except ValueError:
        return None
    if not host or not 0 < port < 65536 or any(c.isspace() for c in host):
        return None
    address = ("[%s]" if ":" in host else "%s") % host + ":%d" % port
    name = ("meshcore-listen://" if receive_only else "meshcore://") + address if kind == MESHCORE else address
    return kind, host, port, name


def _host_port(text):
    endpoint = _endpoint(text)
    return endpoint[1:3] if endpoint else None


class Radio:
    """One LoRa radio on one port (or meshtasticd's API port), read by a thread of its own."""

    kind = ""

    def __init__(self, path, real, port, hub, product=""):
        self.path, self.real, self.port, self.hub = path, real, port, hub
        self.product = product
        self.name = ""
        self.model = ""
        self.firmware = ""
        self.settings = ""
        self.transmit = None       # what the radio's own settings say, when it said
        self.receive_only = False  # an explicitly selected companion connection policy
        self.own = None            # the radio's own node id
        self.state, self.error = STARTING, ""
        self.packets = 0
        self.opened = time.time()
        self.channels = {}         # index: {"index", "name", "role"}
        self.outbox = deque()      # frames to write from the radio's own thread
        self.notice = ""           # the last thing the radio said about settings you applied
        self._stop = threading.Event()
        self._thread = None

    @property
    def networked(self):
        return self.real.startswith("tcp:")

    @property
    def label(self):
        return self.model or self.product or "%s radio" % NETWORK_NAMES[self.kind]

    def info(self):
        ok, why = self.can_send()
        return {"kind": self.kind, "network": NETWORK_NAMES[self.kind], "name": self.name, "label": self.label,
                "port": self.real[4:] if self.networked else os.path.basename(self.real), "path": self.path,
                "real": self.real, "state": self.state, "error": self.error, "settings": self.settings,
                "firmware": self.firmware, "transmit": self.transmit, "packets": self.packets, "own": self.own,
                "networked": self.networked, "channels": self.channel_list(), "can_send": ok, "why_not": why,
                "notice": self.notice, "receive_only": self.receive_only}

    def channel_list(self):
        """The radio's channels without their keys: what the page, the logs and the header may hold."""
        return [{k: v for k, v in c.items() if k != "key"} for _, c in sorted(self.channels.items())]

    def can_send(self, kind="channel", ident=None):
        """(True, "") or (False, why not)."""
        if self.state != LISTENING:
            return False, "The radio is not connected."
        return False, "This radio cannot send."

    def send_text(self, token, kind, ident, text):
        raise ValueError("This radio cannot send.")

    def start(self, threads=True):
        self.state = LISTENING
        if threads:
            try:
                self._thread = threading.Thread(target=self._run, daemon=True, name="lora-%s" % self.kind)
                self._thread.start()
            except (RuntimeError, OSError):
                self.state, self.error = FAILED, "Could not start the LoRa receiver worker. Try again shortly."
                self._stop.set()
                self._close()
                return False
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None and self._thread.ident is not None and self._thread is not threading.current_thread():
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

    def flush(self):
        while self.outbox:
            self.write(self.outbox.popleft())


class MeshtasticRadio(Radio):
    kind = MESHTASTIC

    def __init__(self, path, real, port, hub, product="", frames=(), deframer=None, nonce=None):
        super().__init__(path, real, port, hub, product)
        self.deframer = deframer or Deframer(MESHTASTIC)
        self.nonce = nonce or random.randint(1, 0x7FFFFFFF)
        self.ready = False
        self.lora = None           # meshtastic_lora() of the radio's settings
        self.pending = {}          # packet id: (message token, destination)
        self.short = ""
        self.user_raw = b""        # your User as the radio holds it
        self._beat = time.monotonic()
        self._refresh_at = None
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
        self.flush()
        now = time.monotonic()
        if self._refresh_at is not None and now >= self._refresh_at:
            # Settings were applied: read them back, whether or not the radio restarted for them.
            self._refresh_at = None
            self.write(WAKE + want_config(self.nonce))
        if now - self._beat >= HEARTBEAT_SECONDS:
            self._beat = now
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
                self.lora = lora
                self.settings = "%s · %s" % (lora["region"], lora["preset"])
                self.transmit = lora["transmit"]
                self._name_primary()
        if 10 in f:
            raw = _raw(f, 10) or b""
            index = _uint(_pb(raw), 1) or 0
            channel = meshtastic_channel(raw)
            if channel is None:
                self.channels.pop(index, None)
            else:
                self.channels[index] = channel
                self._name_primary()
            self.hub.keys_changed()
        if 11 in f:
            queue = _pb(_raw(f, 11))
            result, pid = _int(queue, 1) or 0, _uint(queue, 4)
            if result and pid in self.pending:
                token, _ = self.pending.pop(pid)
                self.hub.delivery(token, "failed", "the radio's send queue is full; try again" if result == 1
                                  else "the radio refused it (%d)" % result)
        if 4 in f:
            node = meshtastic_nodeinfo(_raw(f, 4) or b"")
            if node is not None:
                if node["node"] == self.own:
                    self.name = node.get("name") or self.name
                    self.short = node.get("short") or self.short
                    self.model = node.get("hw") or self.model
                    self.user_raw = _raw(_pb(_raw(f, 4) or b""), 2) or self.user_raw
                else:
                    self.hub.known(self, node)
        if 2 in f:
            body = _raw(f, 2) or b""
            inbound = meshtastic_inbound(body)
            if inbound is not None:
                self._inbound(inbound, body)
            own = int(self.own, 16) if self.own else None
            packet = meshtastic_packet(body, own)
            if packet is not None:
                self.packets += 1
                frame = self._frame(body) if packet["kind"] == "encrypted" else None
                if frame is not None:
                    # The radio passed on a frame it holds no key for: try every key you hold.
                    raw, channel = frame
                    self.hub.heard_raw(self, raw, packet["rssi"], packet["snr"], channel)
                else:
                    self.hub.heard(self, packet)
        if _uint(f, 7) == self.nonce:
            self.ready = True
        if _uint(f, 8):
            # The radio restarted: ask again for what it knows.
            self.write(WAKE + want_config(self.nonce))

    def _frame(self, body):
        """An encrypted MeshPacket as the frame that went over the air, and the channel it came in on."""
        f = _pb(body)
        cipher, source = _raw(f, 5), _fixed(f, 1, "<I")
        if not cipher or not source or self.lora is None:
            return None
        dest = _fixed(f, 2, "<I")
        flags = (_uint(f, 9) or 0) & 7 | (1 << 3 if _uint(f, 10) else 0) | ((_uint(f, 15) or 0) & 7) << 5
        header = struct.pack("<IIIBBBB", 0xFFFFFFFF if dest is None else dest, source, _fixed(f, 6, "<I") or 0,
                             flags, (_uint(f, 3) or 0) & 0xFF, 0, 0)
        channel = {"id": "meshtastic-%s" % self.settings.replace(" · ", "-"), "protocol": MESHTASTIC,
                   "frequency_hz": 1, "bandwidth_hz": 250000, "spreading_factor": 11, "coding_rate": 5,
                   "sync_word": lorapipe.MESHTASTIC_SYNC}
        return header + bytes(cipher), channel

    def _name_primary(self):
        for channel in self.channels.values():
            if not channel["name"] or channel.get("default"):
                if channel["role"] == 1 and self.lora and self.lora["preset_code"] is not None:
                    channel.update(name=PRESETS.get(self.lora["preset_code"], "Primary"), default=True)
                elif not channel["name"]:
                    channel.update(name="Primary" if channel["role"] == 1 else "Channel %d" % channel["index"],
                                   default=True)

    def _inbound(self, inbound, body):
        own = int(self.own, 16) if self.own else None
        if inbound[0] == "text":
            _, source, dest, channel, text, _ = inbound
            if source == own:
                return
            if dest == BROADCAST:
                kind, ident = "channel", str(channel)
            elif dest == own:
                kind, ident = "direct", "%08x" % source
            else:
                return
            heard = meshtastic_packet(body, None) or {}
            self.hub.message_in(self, kind, ident, "%08x" % source, "", text, heard.get("rssi"), heard.get("snr"),
                                heard.get("hops"))
            return
        _, source, request, error = inbound
        entry = self.pending.get(request)
        if entry is None:
            return
        token, dest = entry
        if error:
            self.pending.pop(request, None)
            self.hub.delivery(token, "failed", ROUTING_ERRORS.get(error, "error %d" % error))
        elif dest == BROADCAST:
            self.pending.pop(request, None)
            self.hub.delivery(token, "heard", "another node passed it on")
        elif source == dest:
            self.pending.pop(request, None)
            self.hub.delivery(token, "delivered", "")
        else:
            self.hub.delivery(token, "relayed", "a node passed it on; waiting for it to arrive")

    def can_send(self, kind="channel", ident=None):
        if self.state != LISTENING or self.port is None:
            return False, "The radio is not connected."
        if not self.own or self.lora is None:
            return False, "Still reading the radio's settings."
        if not self.lora["region_code"]:
            return False, "The radio's region is not set. Set it on the Radio tab first."
        if not self.lora["transmit"]:
            return False, "Transmit is off in the radio's settings. Turn it on on the Radio tab to send."
        if kind == "channel" and ident is not None and (not str(ident).isdigit() or
                                                         int(ident) not in self.channels):
            return False, "The radio no longer has that channel."
        return True, ""

    def send_text(self, token, kind, ident, text):
        ok, why = self.can_send(kind, ident)
        if not ok:
            raise ValueError(why)
        pid = random.randint(1, 0xFFFFFFFF)
        while pid in self.pending:
            pid = random.randint(1, 0xFFFFFFFF)
        dest = BROADCAST if kind == "channel" else int(ident, 16)
        channel = int(ident) if kind == "channel" else 0
        self.pending[pid] = (token, dest)
        self.outbox.append(text_packet(text, dest, channel, pid, self.lora["hop_limit"]))
        return pid

    def apply(self, region=None, preset=None, transmit=None):
        """Change the radio's region, preset or transmit, keeping every other setting it has."""
        if self.state != LISTENING or self.port is None:
            raise ValueError("The radio is not connected.")
        if not self.own or self.lora is None:
            raise ValueError("Still reading the radio's settings.")
        if region is not None and region not in REGIONS:
            raise ValueError("Unknown region.")
        if preset is not None and preset not in PRESETS:
            raise ValueError("Unknown preset.")
        frame = lora_admin_packet(self.lora["raw"], int(self.own, 16), random.randint(1, 0xFFFFFFFF), region,
                                  preset, transmit)
        self.outbox.append(frame)
        self.notice = "Settings sent. The radio may restart to use them."
        self._refresh_at = time.monotonic() + 4.0

    def _ready(self):
        if self.state != LISTENING or self.port is None:
            raise ValueError("The radio is not connected.")
        if not self.own:
            raise ValueError("Still reading the radio's settings.")

    def set_identity(self, long_name, short_name):
        """Your name on the mesh, as every Meshtastic app shows it, and the 4-letter short name on maps and screens."""
        self._ready()
        long_name, short_name = (long_name or "").strip(), (short_name or "").strip()
        if not long_name or len(long_name.encode("utf-8")) > MT_LONG_NAME_BYTES:
            raise ValueError("Your name must be 1 to %d bytes." % MT_LONG_NAME_BYTES)
        if not short_name or len(short_name.encode("utf-8")) > MT_SHORT_NAME_BYTES:
            raise ValueError("The short name must be 1 to 4 letters.")
        self.outbox.append(admin_packet(owner_admin(self.user_raw, int(self.own, 16), long_name, short_name),
                                        int(self.own, 16), random.randint(1, 0xFFFFFFFF)))
        self.name, self.short = long_name, short_name
        self.notice = "Name saved on the radio. It tells the mesh when it next announces itself."
        self._refresh_at = time.monotonic() + 4.0

    def set_channel(self, index, name, key):
        """Put a channel in slot index (1 to 7; the primary stays as it is), with its name and key."""
        self._ready()
        if not 1 <= int(index) <= 7:
            raise ValueError("Meshtastic radios have 7 channel slots besides the primary one.")
        name = (name or "").strip()
        if not name or len(name.encode("utf-8")) > MT_CHANNEL_NAME_BYTES:
            raise ValueError("A channel name is 1 to %d bytes." % MT_CHANNEL_NAME_BYTES)
        if len(key) not in (0, 1, 16, 32):
            raise ValueError("A key is 16 or 32 bytes.")
        self.outbox.append(admin_packet(channel_admin(int(index), name, bytes(key), 2), int(self.own, 16),
                                        random.randint(1, 0xFFFFFFFF)))
        self.channels[int(index)] = {"index": int(index), "name": name, "role": 2,
                                     "key": meshdecode.decode._key_bytes(bytes(key), MESHTASTIC) if key else b""}
        self.hub.keys_changed()
        self.notice = "Channel %s saved on the radio." % name
        self._refresh_at = time.monotonic() + 4.0

    def remove_channel(self, index):
        self._ready()
        if not 1 <= int(index) <= 7:
            raise ValueError("The primary channel cannot be removed.")
        self.outbox.append(admin_packet(channel_admin(int(index), "", b"", 0), int(self.own, 16),
                                        random.randint(1, 0xFFFFFFFF)))
        self.channels.pop(int(index), None)
        self.hub.keys_changed()
        self._refresh_at = time.monotonic() + 4.0

    def free_slot(self):
        return next((i for i in range(1, 8) if i not in self.channels), None)


class MeshCoreRadio(Radio):
    kind = MESHCORE
    TERMINAL = {"device": {MC_DEVICE_INFO, MC_ERR}, "contacts": {MC_END_CONTACTS, MC_ERR},
                "channel": {MC_CHANNEL_INFO, MC_ERR}, "sync": {MC_CONTACT_MSG, MC_CHANNEL_MSG, MC_CONTACT_MSG3,
                                                               MC_CHANNEL_MSG3, MC_NO_MORE, MC_ERR},
                "send_channel": {MC_OK, MC_ERR}, "send_direct": {MC_SENT, MC_ERR}, "radio": {MC_OK, MC_ERR},
                "self": {MC_SELF_INFO, MC_ERR}, "name": {MC_OK, MC_ERR}, "advert": {MC_OK, MC_ERR},
                "contact": {MC_OK, MC_ERR}, "set_channel": {MC_OK, MC_ERR}}

    def __init__(self, path, real, port, hub, product="", frames=(), deframer=None):
        super().__init__(path, real, port, hub, product)
        self.deframer = deframer or Deframer(MESHCORE)
        self.contacts = {}         # 6-byte key prefix (hex): name, of the contacts the radio keeps
        self.radio = None          # {"freq", "bw", "sf", "cr"}
        self.version = 0
        self.max_channels = 0
        self.repeat = None
        self.public_key = ""
        self._queue = deque()      # (command, tag, yours): one at a time, as the companion protocol answers in order
        self._waiting = None       # (tag, when sent)
        self._acks = {}            # expected ack code: (message token, give up at)
        self._syncing = False
        self._contacts_at = 0.0
        self._want_contacts = True
        for payload in frames:
            self.handle(payload)
        # Protocol v3 first, so messages come with their signal; then what the radio already holds for you.
        self._cmd(bytes([MC_DEVICE_QUERY, 3]), ("device",))
        self._sync()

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

    def _cmd(self, payload, tag, yours=False):
        if self._stop.is_set():
            raise ValueError("The MeshCore companion connection is closed.")
        if yours and self.receive_only:
            raise ValueError("This MeshCore companion connection is receive only.")
        frame_meshcore(payload, yours)      # refuses a command that is not on the lists, before it is queued
        self._queue.append((bytes(payload), tag, yours))

    def _sync(self):
        if not self._syncing:
            self._syncing = True
            self._cmd(bytes([MC_SYNC_NEXT]), ("sync",))

    def step(self):
        for payload in self.deframer.feed(self.read() or b""):
            self.handle(payload)
        now = time.monotonic()
        if self._want_contacts and now - self._contacts_at >= 10.0:
            self._want_contacts = False
            self._contacts_at = now
            self._cmd(bytes([MC_GET_CONTACTS]), ("contacts",))
        self._pump(now)
        for ack, (token, give_up) in list(self._acks.items()):
            if now >= give_up:
                del self._acks[ack]
                self.hub.delivery(token, "unconfirmed", "no reply from it yet; it may be out of reach")

    def _pump(self, now):
        if self._waiting is not None:
            tag, sent = self._waiting
            deadline = 35.0 if self.networked and tag[0] in ("send_channel", "send_direct", "advert") else \
                20.0 if tag[0] == "contacts" else 8.0
            if now - sent < deadline:
                return
            # Companion replies have no command ID. Once a command times out,
            # its late OK must never be consumed as a newer command's reply.
            self.state, self.error = GONE, "MeshCore command timed out; resetting the companion connection"
            self.notice = "The companion did not confirm the request. Reconnect and check its state."
            self._stop.set()
            self._close()
            self.hub.lost(self)
            return
        if self._queue:
            payload, tag, yours = self._queue.popleft()
            self._waiting = (tag, now)
            self.write(frame_meshcore(payload, yours))

    def handle(self, payload):
        if not payload or self._stop.is_set():
            return
        code = payload[0]
        if code == MC_SELF_INFO:
            info = meshcore_self(payload)
            self.own = info.get("node", self.own)
            self.public_key = info.get("public_key", self.public_key)
            self.name = info.get("name", self.name)
            self.settings = info.get("settings", self.settings)
            self.radio = info.get("radio", self.radio)
        elif code == MC_DEVICE_INFO and len(payload) >= 60:
            self.version = payload[1]
            if self.version >= 3:
                self.max_channels = payload[3]
            self.model = _cstr(payload[20:60], 40) or self.model
            self.firmware = _cstr(payload[60:80], 20) or self.firmware
            if self.version >= 9 and len(payload) >= 81:
                self.repeat = payload[80]
        elif code in (MC_CONTACT, MC_PUSH_NEW_ADVERT):
            node = meshcore_contact(payload)
            if node is not None and node["node"] != self.own:
                self.contacts[node["public_key"][:12]] = node.get("name", "")
                self.hub.known(self, node)
        elif code == MC_CHANNEL_INFO:
            channel = meshcore_channel(payload)
            if channel is not None:
                channel["role"] = 1 if channel["index"] == 0 else 2
                self.channels[channel["index"]] = channel
                self.hub.keys_changed()
        elif code in (MC_CONTACT_MSG, MC_CHANNEL_MSG, MC_CONTACT_MSG3, MC_CHANNEL_MSG3):
            message = meshcore_message(payload)
            if message is not None:
                if message["kind"] == "channel":
                    kind, ident, who = "channel", str(message["channel"]), ""
                else:
                    kind, ident = "direct", message["who"]
                    who = ident
                    message["name"] = self.contacts.get(ident, "")
                self.hub.message_in(self, kind, ident, who, message["name"], message["text"], None,
                                    message["snr"], message["hops"])
        elif code == MC_PUSH_ADVERT:
            self._want_contacts = True     # a contact changed: read the list again, at most every 10 s
        elif code == MC_PUSH_WAITING:
            self._sync()
        elif code == MC_PUSH_CONFIRMED and len(payload) >= 5:
            ack = struct.unpack("<I", payload[1:5])[0]
            entry = self._acks.pop(ack, None)
            if entry is not None:
                trip = struct.unpack("<I", payload[5:9])[0] if len(payload) >= 9 else 0
                self.hub.delivery(entry[0], "delivered", "%.1f s round trip" % (trip / 1000.0) if trip else "")
        elif code == MC_PUSH_RX_LOG and len(payload) >= 5:
            # Every frame the radio heard, raw: decoded here like a LoRaPipe frame, with every key you hold.
            snr = struct.unpack("<b", payload[1:2])[0] / 4.0
            rssi = float(struct.unpack("<b", payload[2:3])[0])
            values = self.radio or {}
            channel = {"id": "meshcore-%s" % (self.settings or "companion"), "protocol": MESHCORE,
                       "frequency_hz": int(round(values.get("freq", 0) * 1e6)),
                       "bandwidth_hz": int(round(values.get("bw", 0) * 1000)), "spreading_factor": values.get("sf", 0),
                       "coding_rate": values.get("cr", 0), "sync_word": lorapipe.MESHCORE_SYNC}
            if not (channel["frequency_hz"] and 5 <= channel["spreading_factor"] <= 12 and
                    5 <= channel["coding_rate"] <= 8):
                channel.update(frequency_hz=1, bandwidth_hz=125000, spreading_factor=7, coding_rate=5)
            if not self.public_key or bytes(payload[3:]).find(bytes.fromhex(self.public_key)) < 0:
                self.packets += 1
                self.hub.heard_raw(self, bytes(payload[3:]), rssi, snr, channel)
        if code < 0x80 and self._waiting is not None and code in self.TERMINAL.get(self._waiting[0][0], ()):
            self._finish(code, payload)

    def _disconnect_commands(self):
        """Resolve abandoned commands without guessing whether an in-flight send arrived."""
        detail = ("the companion command timed out before delivery was confirmed" if self.error.startswith(
            "MeshCore command timed out") else "the companion connection closed before delivery was confirmed")
        if self._waiting:
            tag, _ = self._waiting
            if tag[0] in ("send_channel", "send_direct"):
                self.hub.delivery(tag[1], "unconfirmed", detail)
        for _, tag, _ in list(self._queue):
            if tag[0] in ("send_channel", "send_direct"):
                self.hub.delivery(tag[1], "failed", "not sent: the companion connection closed before this queued command was written")
        for token, _ in self._acks.values():
            self.hub.delivery(token, "unconfirmed", detail)
        self._waiting = None
        self._queue.clear()
        self._acks.clear()
        self._syncing = False

    def _finish(self, code, payload):
        """The command waited on was answered (code), or not in time (None)."""
        tag, _ = self._waiting
        self._waiting = None
        what = tag[0]
        error = MC_ERRORS.get(payload[1], "the radio refused it") if code == MC_ERR and len(payload) > 1 else \
            ("the radio refused it" if code == MC_ERR else "the radio did not answer")
        if what == "device":
            if self.max_channels and not self.channels:
                self._cmd(bytes([MC_GET_CHANNEL, 0]), ("channel", 0))
        elif what == "channel":
            following = tag[1] + 1
            if code is not None and following < min(self.max_channels or 8, 40):
                self._cmd(bytes([MC_GET_CHANNEL, following]), ("channel", following))
        elif what == "sync":
            if code in (MC_CONTACT_MSG, MC_CHANNEL_MSG, MC_CONTACT_MSG3, MC_CHANNEL_MSG3):
                self._syncing = False
                self._sync()              # there may be more
            else:
                self._syncing = False
        elif what == "send_channel":
            self.hub.delivery(tag[1], "sent" if code == MC_OK else "failed",
                              "" if code == MC_OK else error)
        elif what == "send_direct":
            if code == MC_SENT and len(payload) >= 10:
                flood, ack, timeout = payload[1], *struct.unpack("<II", payload[2:10])
                if ack:
                    self._acks[ack] = (tag[1], time.monotonic() + max(12.0, timeout / 1000.0 * 1.5))
                self.hub.delivery(tag[1], "sent", "sent to the whole mesh, as it has no route yet" if flood else "")
            else:
                self.hub.delivery(tag[1], "failed", error)
        elif what == "radio":
            self.notice = "Radio settings saved." if code == MC_OK else "The radio refused the settings: %s." % error
            if code == MC_OK:
                self._cmd(APP_START, ("self",))   # read them back
        elif what == "name":
            self.notice = "Name saved on the radio." if code == MC_OK else "The radio refused the name: %s." % error
            self._cmd(APP_START, ("self",))
        elif what == "advert":
            self.notice = "Announced: nodes in reach now have your name and key." if code == MC_OK else \
                "The radio could not announce itself: %s." % error
        elif what == "contact":
            if code != MC_OK:
                self.contacts.pop(tag[1], None)
                self.notice = "The radio could not add that node as a contact: %s." % error
        elif what == "set_channel":
            self.notice = ("Channel saved on the radio." if code == MC_OK else
                           "The radio refused the channel: %s." % error)
            self._cmd(bytes([MC_GET_CHANNEL, tag[1]]), ("channel", 10 ** 6))   # read it back, and only it

    def can_send(self, kind="channel", ident=None):
        if self.state != LISTENING or self.port is None:
            return False, "The radio is not connected."
        if self.receive_only:
            return False, "This MeshCore companion connection is receive only."
        if not self.own:
            return False, "Still reading the radio's settings."
        if kind == "direct" and ident is not None and str(ident)[:12] not in self.contacts and \
                not self.hub.public_key_of(MESHCORE, str(ident)):
            return False, ("MeshCore needs a node's key to message it. It comes with the node's advert: wait until "
                           "you hear one.")
        if kind == "channel" and ident is not None and (not str(ident).isdigit() or
                                                         int(ident) not in self.channels):
            return False, "The radio no longer has that channel."
        return True, ""

    def text_room(self, kind):
        """How many bytes a message may have: a channel message carries "<your name>: " too."""
        if kind == "channel":
            return max(20, MC_TEXT_BYTES - len(self.name.encode("utf-8")) - 2)
        return MC_TEXT_BYTES

    def send_text(self, token, kind, ident, text):
        ok, why = self.can_send(kind, ident)
        if not ok:
            raise ValueError(why)
        stamp = struct.pack("<I", int(time.time()))
        body = text.encode("utf-8")
        if kind == "channel":
            self._cmd(bytes([MC_SEND_CHANNEL_TXT, 0, int(ident)]) + stamp + body, ("send_channel", token), True)
        else:
            prefix = str(ident)[:12]
            if prefix not in self.contacts:
                self.add_contact(self.hub.public_key_of(MESHCORE, prefix))
            self._cmd(bytes([MC_SEND_TXT, 0, 0]) + stamp + bytes.fromhex(prefix) + body,
                      ("send_direct", token), True)
        return token

    def add_contact(self, public_key):
        """Make a node heard over the air one of the radio's contacts, so that it can be messaged: its key, name, kind
        and place, from its signed advert."""
        node = self.hub.node((MESHCORE, public_key[:16])) or {}
        key = bytes.fromhex(public_key)
        kinds = {v: k for k, v in MC_ROLES.items()}
        place = node.get("position") or (0.0, 0.0)
        frame = bytes([MC_ADD_CONTACT]) + key + bytes([kinds.get(node.get("role"), 1), 0, 0xFF]) + bytes(64) + \
            (node.get("name") or "").encode("utf-8")[:31].ljust(32, b"\0") + struct.pack("<I", int(time.time())) + \
            struct.pack("<ii", int(place[0] * 1e6), int(place[1] * 1e6))
        self.contacts[public_key[:12]] = node.get("name") or ""
        self._cmd(frame, ("contact", public_key[:12]), True)

    def set_identity(self, long_name, short_name=None):
        """Your name on MeshCore (one name, up to 31 bytes), then an advert so that nodes in reach learn it."""
        if self.state != LISTENING or self.port is None or not self.own:
            raise ValueError("The radio is not connected.")
        name = (long_name or "").strip()
        if not name or len(name.encode("utf-8")) > MC_NAME_BYTES:
            raise ValueError("Your MeshCore name must be 1 to %d bytes." % MC_NAME_BYTES)
        self._cmd(bytes([MC_SET_NAME]) + name.encode("utf-8"), ("name",), True)
        self.name = name
        self.announce()

    def announce(self, flood=True):
        """Send your advert: your name and key, so that others can message you. Only when you ask."""
        if self.state != LISTENING or self.port is None:
            raise ValueError("The radio is not connected.")
        self._cmd(bytes([MC_SEND_ADVERT, 1 if flood else 0]), ("advert",), True)

    def set_channel(self, index, name, key):
        if self.state != LISTENING or self.port is None or not self.own:
            raise ValueError("The radio is not connected.")
        limit = self.max_channels or 8
        if not 0 <= int(index) < limit:
            raise ValueError("This radio has channel slots 0 to %d." % (limit - 1))
        name = (name or "").strip()
        if not name or len(name.encode("utf-8")) > MC_CHANNEL_NAME_BYTES:
            raise ValueError("A channel name is 1 to %d bytes." % MC_CHANNEL_NAME_BYTES)
        if len(key) != 16:
            raise ValueError("MeshCore channel keys are 16 bytes.")
        self._cmd(bytes([MC_SET_CHANNEL, int(index)]) + name.encode("utf-8").ljust(32, b"\0") + bytes(key),
                  ("set_channel", int(index)), True)
        self.channels[int(index)] = {"index": int(index), "name": name, "role": 1 if int(index) == 0 else 2,
                                     "key": bytes(key)}
        self.hub.keys_changed()

    def remove_channel(self, index):
        if self.state != LISTENING or self.port is None:
            raise ValueError("The radio is not connected.")
        if int(index) == 0:
            raise ValueError("Public, the first channel, stays.")
        self._cmd(bytes([MC_SET_CHANNEL, int(index)]) + bytes(48), ("set_channel", int(index)), True)
        self.channels.pop(int(index), None)
        self.hub.keys_changed()

    def free_slot(self):
        return next((i for i in range(1, self.max_channels or 8) if i not in self.channels), None)

    def apply(self, freq=None, bw=None, sf=None, cr=None):
        """New frequency (MHz), bandwidth (kHz), spreading factor and coding rate (5 to 8, for 4/5 to 4/8)."""
        if self.networked:
            raise ValueError("Configure the shared radio on the MeshCore companion host.")
        if self.state != LISTENING or self.port is None:
            raise ValueError("The radio is not connected.")
        now = self.radio or {}
        freq, bw = freq if freq is not None else now.get("freq"), bw if bw is not None else now.get("bw")
        sf, cr = sf if sf is not None else now.get("sf"), cr if cr is not None else now.get("cr")
        if None in (freq, bw, sf, cr):
            raise ValueError("Still reading the radio's settings.")
        f_khz, bw_hz = int(round(freq * 1000)), int(round(bw * 1000))
        if not (150000 <= f_khz <= 2500000 and 7000 <= bw_hz <= 500000 and 5 <= sf <= 12 and 5 <= cr <= 8):
            raise ValueError("Those values are outside what MeshCore takes.")
        payload = bytes([MC_SET_RADIO]) + struct.pack("<II", f_khz, bw_hz) + bytes([int(sf), int(cr)])
        if self.repeat is not None:
            payload += bytes([self.repeat])      # newer firmware turns repeating off unless told to keep it
        self._cmd(payload, ("radio",), True)
        self.notice = "Settings sent."


class LoRaPipeRadio(Radio):
    """A LoRaPipe radio: raw frames on whatever channel the capture plan says, decoded here with your keys. Listens
    only: it never transmits, and its settings lapse by themselves five minutes after the last renewal."""

    kind = LORAPIPE

    def __init__(self, path, real, port, hub, product="", version=""):
        super().__init__(path, real, port, hub, product)
        self.firmware = version
        self.model = "LoRaPipe" + (" on %s" % product if product else "")
        self.transmit = False
        self.reader = lorapipe.LineReader(port) if port is not None else None
        self.plan, self.index, self.dwell = [], 0, lorapipe.DEFAULT_DWELL
        self.channel = None
        self.renew_at = self.hop_at = 0.0
        self.hop_started = 0.0
        self.counts = {}           # channel id: {"packets", "decoded", "last", "best"}
        self.malformed = self.retunes = self.dropped = 0
        self._want = None          # (plan, dwell): a new plan from the Capture tab, taken up by the radio's thread
        self._hop = 0              # +1 / -1: hop by hand

    # Settings, from any thread
    def configure(self, plan, dwell):
        plan = [c for c in plan if c is not None]
        if plan:
            self._want = (plan, lorapipe.dwell(dwell))

    def hop(self, step=1):
        self._hop = 1 if step >= 0 else -1

    def info(self):
        out = super().info()
        now = time.monotonic()
        out.update(channel=self.channel.id if self.channel else "", channel_label=self.channel.short if self.channel
                   else "", channel_settings=self.channel.settings if self.channel else "",
                   plan=[c.id for c in self.plan], dwell=self.dwell,
                   hop_in=max(0.0, self.hop_at - now) if len(self.plan) > 1 and self.channel else None,
                   counts={k: dict(v) for k, v in self.counts.items()}, malformed=self.malformed,
                   retunes=self.retunes)
        return out

    # The radio's thread
    def step(self):
        want, self._want = self._want, None
        if want is not None:
            self.plan, self.dwell = want
            self.index = 0
            self._tune(self.plan[0])
        if not self.plan:
            want = self.hub.capture_plan()
            if want:
                self.plan, self.dwell = want
                self.index = 0
                self._tune(self.plan[0])
            else:
                time.sleep(0.25)
                return
        now = time.monotonic()
        step, self._hop = self._hop, 0
        if step and len(self.plan) > 1:
            self.index = (self.index + step) % len(self.plan)
            self._tune(self.plan[self.index])
        elif len(self.plan) > 1 and now >= self.hop_at:
            self.index = (self.index + 1) % len(self.plan)
            self._tune(self.plan[self.index])
        elif now >= self.renew_at:
            self._tune(self.channel or self.plan[self.index % len(self.plan)])
        line = self.reader.line(time.monotonic() + 0.25)
        if line is None:
            return
        rx = lorapipe.parse_rxlog(line)
        if rx is None:
            if b"RXLOG" in line:
                self.malformed += 1
            return
        _, rssi, snr, raw = rx
        channel = self.channel
        count = self.counts.setdefault(channel.id, {"packets": 0, "decoded": 0, "last": None, "best": None})
        count["packets"] += 1
        count["last"] = time.time()
        if count["best"] is None or rssi > count["best"]:
            count["best"] = rssi
        self.packets += 1
        packet = self.hub.heard_raw(self, raw, rssi, snr, channel)
        if packet is not None and packet.get("status") == "decoded":
            count["decoded"] += 1

    def _command(self, command, expect):
        """Send one CLI command and wait for its answer. Commands are built here from checked channels, never typed."""
        self.write(command.encode("ascii") + b"\r\n")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not self._stop.is_set():
            line = self.reader.line(deadline)
            if line is None:
                break
            if b"RXLOG" in line:
                self.dropped += 1          # a frame heard while changing channel would be labelled wrongly
                continue
            answer = lorapipe.reply_of(line)
            if answer is None:
                continue
            if answer.startswith(("Error", "Unknown", "unknown")):
                raise ValueError("LoRaPipe refused %s: %s" % (command.split()[0], answer[:60]))
            if expect in answer:
                return answer
        if self._stop.is_set():
            raise OSError("stopped")
        raise ValueError("LoRaPipe did not answer %s" % command.split()[0])

    def _tune(self, channel):
        self._command("rxlog off", "rxlog off")
        self._command(channel.command(), "OK")
        # The firmware takes the new settings 2 s after it answers; frames until then belong to the old channel.
        if self._stop.wait(lorapipe.SETTLE_SECONDS):
            raise OSError("stopped")
        self.reader.buf.clear()
        try:
            self.port.reset_input_buffer()
        except Exception:
            pass
        self._command("rxlog on", "rxlog on")
        now = time.monotonic()
        if channel is not self.channel or now >= self.hop_at:
            self.hop_started = now
            self.hop_at = now + self.dwell
        self.channel = channel
        self.renew_at = now + lorapipe.RENEW_SECONDS
        self.retunes += 1
        self.settings = "%s · %s" % (channel.id, channel.settings)
        self.error = ""

    def _close(self):
        port = self.port
        if port is not None:
            try:
                port.write(b"rxlog off\r\n")
            except Exception:
                pass
        super()._close()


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
        self.telemetry = {}                    # the latest of every telemetry reading it sent
        self.firmware = self.region = self.preset = ""   # from a Meshtastic map report
        self.neighbors = []                    # the nodes it says it hears directly (Meshtastic neighbor info)
        self.relayed = 0                       # MeshCore packets it passed on to you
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
        if isinstance(info.get("telemetry"), dict):
            self.telemetry.update(info["telemetry"])
        for key, attr in (("firmware_version", "firmware"), ("region", "region"), ("modem_preset", "preset")):
            if isinstance(info.get(key), str) and info[key]:
                setattr(self, attr, info[key][:40])
        if isinstance(info.get("neighbors"), list):
            self.neighbors = [str(n)[:16] for n in info["neighbors"][:32]]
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
                "voltage": self.voltage, "temperature": self.temperature, "public_key": self.public_key,
                "telemetry": dict(self.telemetry), "firmware": self.firmware, "region": self.region,
                "preset": self.preset, "neighbors": list(self.neighbors), "relayed": self.relayed}


def _metres(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def _stem(path):
    name = Path(path).name
    for tail in (".wigle.csv", ".mesh.json.gz", ".lora.jsonl", ".lora.pcap"):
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
        self.pcap = self.logs / ("%s%s.pcap.part" % (PART_PREFIX, self.stem))
        self.lines = 0
        self.frames = 0
        self.opened = time.monotonic()
        self._out = None
        self._pcap = None
        self._journaled = time.monotonic()

    def _free_stem(self, epoch):
        serial = 0
        while True:
            stem = _stem(wigle.log_filename(epoch, serial))
            names = (stem + ".wigle.csv", stem + ".mesh.json.gz", stem + ".lora.jsonl", stem + ".lora.pcap",
                     "%s%s.jsonl.part" % (PART_PREFIX, stem), "%s%s.mesh.part" % (PART_PREFIX, stem),
                     "%s%s.pcap.part" % (PART_PREFIX, stem))
            if not any((self.logs / name).exists() for name in names):
                return stem
            serial += 1

    def final_stem(self):
        if self.drive is not None:
            stem = _stem(self.drive)
            if not any((self.logs / (stem + tail)).exists() for tail in (".mesh.json.gz", ".lora.jsonl", ".lora.pcap")):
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

    def capture(self, frame, packet, when):
        """One raw frame into the segment's PCAP (LoRaTAP, which Wireshark reads)."""
        if self._pcap is None:
            self.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.pcap.exists():
                self.pcap.unlink()
            self._pcap = loratap.PCAPWriter(self.pcap)
        self._pcap.append({"timestamp": when, "raw_hex": frame["raw"].hex(), "profile": frame["profile"],
                           "rssi_dbm": packet.get("rssi"), "snr_db": packet.get("snr") or 0.0, "crc_ok": True})
        self.frames += 1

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
        if self._pcap is not None:
            try:
                self._pcap.flush()
            except (OSError, ValueError):
                pass
        if self.mesh.changed and len(self.mesh):
            mesh.save_journal(self.journal, self.mesh, self.final_stem() + ".mesh.json.gz", now)

    def finish(self, now):
        """Write the mesh file and give the packet log its name. Returns the files written."""
        stem, done = self.final_stem(), []
        if self._out is not None:
            self._out.close()
            self._out = None
        if self._pcap is not None:
            self._pcap.close()
            self._pcap = None
        if self.pcap.exists():
            os.replace(self.pcap, self.logs / (stem + ".lora.pcap"))
            done.append(self.logs / (stem + ".lora.pcap"))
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


def _span(seconds):
    seconds = int(seconds)
    return "%d s" % seconds if seconds < 90 else "%d min" % round(seconds / 60.0)


def _app():
    from . import __version__
    return "Quartermaster Desktop %s" % __version__


def recover(logs):
    """Finish the segments a crash or a power cut left open. Returns the files written."""
    logs, done = Path(logs), []
    try:
        journals = sorted(logs.glob(PART_PREFIX + "*.mesh.part"))
        parts = sorted(logs.glob(PART_PREFIX + "*.jsonl.part"))
        pcaps = sorted(logs.glob(PART_PREFIX + "*.pcap.part"))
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
    for part in pcaps:
        stem = part.name[len(PART_PREFIX):-len(".pcap.part")]
        target = logs / (names.get(stem, stem) + ".lora.pcap")
        if target.exists():
            target = logs / (stem + ".lora.pcap")
        try:
            if not target.exists():
                os.replace(part, target)
                done.append(target)
        except OSError:
            faults.note("Finishing an earlier LoRa capture")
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
                 clock=time.time, threads=True, enabled=True, max_hdop=None, messages_path=None,
                 sys_usb=SYS_USB, hosts=(), tcp_factory=TcpPort, capture=None, keys=()):
        self.logs = Path(logs)
        self.gps = gps or (lambda: {"valid": False})
        self.active_log = active_log or (lambda: None)
        self.on_change = on_change or (lambda kind, name: None)
        self.on_saved = None          # called when a file of mesh nodes is ready to upload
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
        self.saved_at = None          # when the last file of mesh nodes was finished
        self.error = ""
        self._seen = {}               # real path: first seen
        self._tries = {}              # real path: (count, next try)
        self._drive = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._scanned = 0.0
        # Sticks that meshtasticd runs, and meshtasticd itself
        self.sys_usb = sys_usb
        self.tcp_factory = tcp_factory
        self.hosts = list({e[:3]: e[3] for h in (hosts or ()) if (e := _endpoint(h))}.values())
        self.sticks = []
        self.daemon = {"installed": None, "running": None, "platform": host_platform()}
        self._daemon_checked = 0.0
        self._host_tries = {}         # "tcp:host:port": next try (monotonic)
        self.host_errors = {}         # "host:port": why it did not answer
        self._host_drops = Counter()  # "tcp:host:port": connections that ended soon after they opened
        # What happened on each USB serial port, for the Radio tab
        self.reports = {}             # real path: {"port", "usb_id", "product", "words", "state"}
        self._ask = set()             # ports you asked to try, whatever maker they are
        # Messages
        self.messages_path = Path(messages_path) if messages_path else None
        self.messages = []
        self.unread = Counter()
        self.opened = {}              # conversations opened without a message yet: id: label
        self._msg_seq = 0
        self._msg_dirty = False
        self._msg_saved = 0.0
        self._load_messages()
        # Raw capture (LoRaPipe radios, and the raw frames MeshCore companions pass on)
        self.capture = {"region": "", "mode": "hop", "channel": "", "dwell": lorapipe.DEFAULT_DWELL}
        self.capture.update({k: v for k, v in (capture or {}).items() if k in self.capture})
        self.user_keys = [dict(k) for k in (keys or ()) if isinstance(k, dict)]
        self._keyring = None
        self._heard_texts = deque(maxlen=400)   # (network, sender, packet id or text hash): rebroadcasts heard again
        self.forged = 0                          # MeshCore adverts whose signature does not match their key
        self.decoded = Counter()                 # decode status: decoded, encrypted, ...

    # Life
    def start(self):
        try:
            self.written += recover(self.logs)
        except Exception:
            faults.note("Finishing an earlier LoRa log")
        if self.threads and self._thread is None:
            self._stop.clear()
            try:
                self._thread = threading.Thread(target=self._loop, daemon=True, name="lora")
                self._thread.start()
            except (RuntimeError, OSError):
                self._stop.set()
                if self._thread is None or self._thread.ident is None:
                    self._thread = None
                self.error = "Could not start LoRa discovery. Restart the app to try again."
                return False
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            if self._thread.ident is not None and self._thread is not threading.current_thread():
                self._thread.join(5)
            if not self._thread.is_alive():
                self._thread = None
        self._let_go_all()
        self.close_segment()
        self.save_messages(force=True)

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
        if self.scanning and now - self._scanned >= SCAN_SECONDS:
            self._scanned = now
            if self.enabled:
                self.scan()
                self.scan_daemons()
            else:
                self.sticks = spi_sticks(self.sys_usb)     # shown on the Radio tab, but left alone
        self._follow_drive()
        with self._lock:
            if self.segment is not None:
                try:
                    self.segment.checkpoint(self.clock())
                except OSError:
                    faults.note("Saving the LoRa journal")
                if self._drive is None and time.monotonic() - self.segment.opened >= ROLL_SECONDS:
                    self.close_segment()
        self.save_messages()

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

    def candidates(self, everything=False):
        """USB serial ports a LoRa radio may be on: [(name, path to open, real path, usb id, product)]. Every USB
        serial port when everything."""
        native = self.sys_tty == hardware.SYS_TTY and self.dev == Path("/dev")
        if native and (WINDOWS or MACOS):
            ports = hardware.windows_serial() if WINDOWS else mac_serial_ports()
            found, seen = [], set()
            for port in ports:
                real, usb_id = port["real"], port["usb_id"].lower()
                key = real.casefold() if WINDOWS else real
                if key in seen or port.get("adsbee") or usb_id in SPI_STICK_IDS:
                    continue
                if not everything and usb_id.split(":")[0] not in LORA_VIDS:
                    continue
                seen.add(key)
                found.append((port["name"], port["path"], real, usb_id, port["label"]))
            return found
        links = hardware.by_id_links(self.by_id)
        out = []
        for name in hardware.usb_serial_names(self.sys_tty):
            usb_id, product = _usb_info(name, self.sys_tty)
            if not everything and usb_id.split(":")[0] not in LORA_VIDS:
                continue
            real = os.path.realpath(str(self.dev / name))
            out.append((name, links.get(real, str(self.dev / name)), real, usb_id, product))
        return out

    def _report(self, real, name, usb_id, product, words, state="skip"):
        self.reports[real] = {"real": real, "port": name, "usb_id": usb_id, "product": product, "words": words,
                              "state": state}

    def scan(self):
        found = self.candidates(everything=True)
        present = {item[2] for item in found}
        now = time.monotonic()
        for real in list(self._seen):
            if real not in present:
                self._seen.pop(real, None)
                self._tries.pop(real, None)
        for real in list(self.reports):
            if real not in present:
                self.reports.pop(real, None)
                self._ask.discard(real)
        gps = self.gps_source()
        # Only in Auto does the GPS try every port; a GPS on gpsd, off, or on one chosen port never gets to the rest.
        gps_tries_all = gps in (None, "auto")
        gps = hardware.gps_device(gps)
        for name, path, real, usb_id, product in found:
            self._seen.setdefault(real, now)
            if self._stop.is_set() or not self.enabled:
                return
            asked = real in self._ask
            radio = self.radios.get(real)
            if real == gps:
                if radio is not None:
                    radio.stop()
                    # A running radio releases its lease from its own finally block.
                    if radio._thread is None:
                        self.lost(radio)
                self._report(real, name, usb_id, product, "Chosen as the GPS in Settings", "gps")
                continue
            if radio is not None:
                self._report(real, name, usb_id, product, "%s %s" % (NETWORK_NAMES[radio.kind], radio.label), "radio")
                continue
            if usb_id.split(":")[0] not in LORA_VIDS and not asked:
                self._report(real, name, usb_id, product, "Not a maker LoRa boards use, so not asked", "other")
                continue
            mark, holder = hardware.port_mark(real), hardware.port_holder(real)
            if mark in ("node", "gps", "dragon"):
                words = {"node": "A Quartermaster node", "gps": "The GPS", "dragon": "A Dragon Detector"}[mark]
                self._report(real, name, usb_id, product, words, mark)
                continue
            if holder is not None:
                self._report(real, name, usb_id, product, "Being checked by the %s" % (
                    "GPS" if holder == "gps" else "node finder" if holder == "node" else holder), "wait")
                continue
            if not asked and mark != "checked" and gps_tries_all and GPS_NAME.search(product or ""):
                # A port whose USB name says GPS is the GPS's to try first, however long the GPS takes to get round
                # to it: asking it for a radio meanwhile would keep the GPS out. A plain CP210x or CH340 bridge is a
                # LoRa board as often as a GPS, so it only waits the usual few seconds.
                self._report(real, name, usb_id, product, "Looks like a GPS: left to the GPS first", "wait")
                continue
            if not asked and now - self._seen[real] < SETTLE_SECONDS:
                self._report(real, name, usb_id, product, "Just plugged in: the GPS and node finder look first",
                             "wait")
                continue
            count, after = self._tries.get(real, (0, 0.0))
            if not asked and (count >= len(RETRIES) or now < after):
                if count >= len(RETRIES):
                    self._report(real, name, usb_id, product, "No Meshtastic, MeshCore or LoRaPipe answer after %d tries"
                                 % count, "none")
                continue
            if self._factory() is None:
                return
            self._ask.discard(real)
            self._report(real, name, usb_id, product, "Asking it now", "wait")
            if not self.probe(path, real, product):
                self._tries[real] = (count + 1, time.monotonic() + RETRIES[min(count, len(RETRIES) - 1)])
                report = self.reports.get(real, {})
                if report.get("state") == "wait":
                    again = RETRIES[min(count, len(RETRIES) - 1)]
                    self._report(real, name, usb_id, product, "No Meshtastic, MeshCore or LoRaPipe answer (try %d of %d%s)" % (
                        count + 1, len(RETRIES), ", again in %s" % _span(again) if count + 1 < len(RETRIES) else ""),
                        "none")

    def ask_port(self, real):
        """Try a port now, whatever maker its USB chip is from: for a radio on a bridge not on the list."""
        self._ask.add(real)
        self._tries.pop(real, None)
        self._scanned = 0.0

    def probe(self, path, real, product=""):
        """Ask one port whether a Meshtastic or MeshCore radio is there. True when one is."""
        if not hardware.hold_port(real, "lora"):
            return False
        radio = None
        try:
            port = open_port(path, self.factory)
        except (OSError, ValueError) as exc:
            hardware.let_go_port(real, "lora")
            report = self.reports.get(real)
            if report is not None:
                denied = isinstance(exc, PermissionError) or getattr(exc, "errno", None) == 13 or \
                    "ermission denied" in str(exc)
                report.update(state="error", words=(
                    hardware.serial_permission(path) if denied else
                    "Could not open it: %s" % (getattr(exc, "strerror", None) or exc)))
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
                else:
                    try:
                        port.reset_input_buffer()
                    except Exception:
                        pass
                    found = lorapipe.probe(port)
                    if found is not None and found[1]:
                        radio = LoRaPipeRadio(path, real, port, self, product, found[0])
                    elif found is not None:
                        report = self.reports.get(real)
                        if report is not None:
                            report.update(state="none", words="A MeshCore repeater or room server (%s): its command "
                                          "line has no raw capture. Flash LoRaPipe to capture with it." % found[0])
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
        return self._add(radio)

    def _add(self, radio):
        with self._lock:
            self.radios[radio.real] = radio
            if self.segment is not None:
                self.segment.note_radio(radio.info())
        if radio.start(self.threads) is False:
            self.lost(radio)
            self.on_change("error", radio.error)
            return False
        self.on_change("added", "LoRa %s on %s" % (radio.label, radio.info()["port"]))
        return True

    # meshtasticd, for the sticks it runs
    def scan_daemons(self, force=False):
        """Look for USB-to-SPI sticks, local meshtasticd and explicitly configured companion hosts."""
        now = time.monotonic()
        sticks = spi_sticks(self.sys_usb)
        for stick in sticks:
            if not any(s["usb_id"] == stick["usb_id"] and s["serial"] == stick["serial"] for s in self.sticks):
                self.on_change("stick", stick["label"])
                self._host_tries.pop("tcp:" + DAEMON, None)
        self.sticks = sticks
        if (sticks or MACOS) and (force or now - self._daemon_checked >= 10.0):
            self._daemon_checked = now
            self.daemon = {"installed": meshtasticd_installed(), "running": meshtasticd_running(),
                           "platform": host_platform()}
        for text in [DAEMON] + list(self.hosts):
            endpoint = _endpoint(text)
            if endpoint is None:
                continue
            real = "tcp:" + endpoint[3]
            if real in self.radios or self._stop.is_set() or not self.enabled:
                continue
            if not force and now < self._host_tries.get(real, 0.0):
                continue
            local = text == DAEMON
            wait = DAEMON_SECONDS if (not local or sticks or self.daemon.get("running")) else DAEMON_IDLE_SECONDS
            self._host_tries[real] = now + wait
            self.probe_host(text)

    def retry_daemons(self):
        """Look for meshtasticd again on the next scan (after it was set up), from any thread."""
        self._host_tries.clear()
        self._host_drops.clear()
        self._daemon_checked = 0.0
        self._scanned = 0.0

    def probe_host(self, text):
        """Ask only the selected companion protocol; raw modem TCP endpoints are not probed."""
        endpoint = _endpoint(text)
        if endpoint is None or self._stop.is_set() or not self.enabled:
            return False
        kind, host, port_number, name = endpoint
        real = "tcp:" + name
        configured = name in self.hosts
        if real in self.radios:
            return True
        try:
            port = self.tcp_factory(host, port_number)
        except (OSError, ValueError) as exc:
            self.host_errors[name] = "not answering (%s)" % (getattr(exc, "strerror", None) or exc)
            return False
        try:
            answer = (MeshCoreRadio if kind == MESHCORE else MeshtasticRadio).probe(port, wait=4.0)
        except (OSError, ValueError) as exc:
            answer = None
            self.host_errors[name] = "closed the connection (%s)" % (getattr(exc, "strerror", None) or exc)
        if (answer is None or self._stop.is_set() or not self.enabled or real in self.radios or
                (configured and name not in self.hosts)):
            port.close()
            if answer is None:
                self.host_errors.setdefault(name, "answered, but not as a %s companion" % NETWORK_NAMES[kind])
            return False
        self.host_errors.pop(name, None)
        if kind == MESHCORE:
            frames, deframer = answer
            radio = MeshCoreRadio(name, real, port, self, "MeshCore TCP companion", frames, deframer)
            radio.receive_only = name.startswith("meshcore-listen://")
        else:
            nonce, frames, deframer = answer
            product = "meshtasticd"
            if name == DAEMON and self.sticks:
                product = "%s (meshtasticd)" % self.sticks[0]["label"]
            radio = MeshtasticRadio("tcp://" + name, real, port, self, product, frames, deframer, nonce)
            if radio.model in ("Linux (meshtasticd)", "") and self.sticks and name == DAEMON:
                radio.model = self.sticks[0]["label"]
        if not self._add(radio):
            self.host_errors[name] = radio.error
            return False
        return True

    def add_host(self, text):
        """A Meshtastic host, or an explicit meshcore:// companion. The normalised name, or None."""
        endpoint = _endpoint(text)
        if endpoint is None:
            return None
        name = endpoint[3]
        for previous in list(self.hosts):
            if previous != name and _endpoint(previous)[:3] == endpoint[:3]:
                self.remove_host(previous)  # One policy/connection per companion, avoiding client eviction loops.
        if name != DAEMON and name not in self.hosts:
            self.hosts.append(name)
        self._host_tries.pop("tcp:" + name, None)
        return name

    def remove_host(self, name):
        if name in self.hosts:
            self.hosts.remove(name)
        radio = self.radios.get("tcp:" + name)
        if radio is not None:
            radio.stop()
            self.lost(radio)
        self.host_errors.pop(name, None)

    def lost(self, radio):
        """From a radio's thread, as it ends: unplugged, or stopped."""
        with self._lock:
            if self.radios.get(radio.real) is not radio:
                return  # A stopped or replaced worker cannot evict or back off the current connection.
            del self.radios[radio.real]
        if isinstance(radio, MeshCoreRadio):
            radio._disconnect_commands()
        if not radio.networked:
            hardware.mark_port(radio.real, None)
            hardware.let_go_port(radio.real, "lora")
            self._tries.pop(radio.real, None)
        else:
            # meshtasticd serves one app at a time and drops the older connection for a newer one. Another app
            # that keeps reconnecting would fight Quartermaster for it, so each quick drop waits longer.
            if time.time() - radio.opened >= DROP_RESET_SECONDS:
                self._host_drops.pop(radio.real, None)
            self._host_drops[radio.real] += 1
            drops = self._host_drops[radio.real]
            # Bound the exponent too: a long-running companion conflict must
            # not overflow before min() can apply the reconnect ceiling.
            max_exponent = max(0, math.ceil(math.log2(DROP_MAX_SECONDS / DAEMON_SECONDS)))
            wait = min(DROP_MAX_SECONDS, DAEMON_SECONDS * 2 ** min(drops - 1, max_exponent))
            self._host_tries[radio.real] = time.monotonic() + wait
            if drops >= 3 and not self._stop.is_set():
                self.host_errors[radio.real[4:]] = (
                    "keeps closing the connection. Companion hosts may serve one app at a time, so another app may be "
                    "connected to it; trying again in %s" % _span(wait))
        for token, _ in list(getattr(radio, "pending", {}).values()):
            # Serial and TCP can both disconnect after the packet was written.
            # Pending Meshtastic IDs do not prove whether RF transmission took
            # place, so a missing delivery confirmation is not "not sent".
            self.delivery(token, "unconfirmed", "the companion connection closed before delivery was confirmed"
                          if radio.networked else "the radio disconnected before delivery was confirmed")
        if radio.state == GONE:
            self.on_change("removed", "LoRa %s on %s" % (radio.label, radio.info()["port"]))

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

    def heard(self, radio, packet, frame=None):
        """A packet heard over the air, from a radio's thread. frame: the raw frame and the channel it came in on
        ({"raw", "profile"}), for the PCAP, when the radio gave the frame itself."""
        if packet.get("via_mqtt"):
            self.mqtt += 1
            return
        if packet.get("rssi") is None:
            return
        when = self.clock()
        place = self._place(when)
        record = {"rec": "packet", "t": round(when, 3), "network": packet.get("network") or "",
                  "node": packet.get("node") or "", "name": packet.get("name", ""), "short": packet.get("short", ""),
                  "role": packet.get("role", ""), "kind": packet.get("kind", "other"), "to": packet.get("to", ""),
                  "channel": packet.get("channel"), "rssi": packet["rssi"], "snr": packet.get("snr"),
                  "hops": packet.get("hops"), "lat": round(place[0], 7) if place else None,
                  "lon": round(place[1], 7) if place else None, "acc": place[2] if place else None,
                  "radio": radio.kind}
        if packet.get("position"):
            record["node_lat"], record["node_lon"] = packet["position"]
        for key in ("battery", "voltage", "temperature", "length"):
            if packet.get(key) is not None:
                record[key] = packet[key]
        if frame is not None:
            record["ch"] = frame["profile"].get("id", "")
            record["freq"] = frame["profile"]["frequency_hz"]
            record["dec"] = packet.get("status", "")
            record["bytes"] = len(frame["raw"])
        # What the page shows besides: the inspector's lines, the frame, and text heard on a channel (never logged).
        shown = dict(record)
        for key in ("details", "text", "channel_name", "sender", "path", "route", "packet_id", "telemetry",
                    "neighbors", "public_key", "hw", "bad_signature", "status"):
            if packet.get(key) not in (None, "", [], {}):
                shown[key] = packet[key]
        if frame is not None:
            shown["raw"] = frame["raw"].hex()
            shown["settings"] = frame["profile"]
        with self._lock:
            self.total += 1
            node = self._node(record["network"], packet.get("node"))
            if node is not None:
                node.radios.add(radio.real)
                node.hear(packet, when, place)
                if not record["name"] and node.name:
                    record["name"] = shown["name"] = node.name
            if record["network"] == MESHCORE and packet.get("path"):
                self._credit_relay(packet["path"][-1])
            self.packets.append(shown)
            if not self.enabled:
                return
            segment = self._segment(when)
            try:
                segment.write(record)
                if frame is not None:
                    segment.capture(frame, packet, when)
                if segment.lines >= SEGMENT_LINES:
                    self._rotate(when)
            except (OSError, ValueError):
                self.error = "Cannot write the LoRa log"
                faults.note("Writing the LoRa log")
            if node is not None and record["network"] in mesh.NETWORKS:
                engine = {"network": record["network"], "node": packet["node"], "hops": packet.get("hops"),
                          "via_mqtt": False, "name": node.name, "short_name": node.short, "role": node.role}
                if record["network"] == MESHCORE and node.public_key:
                    engine["public_key"] = node.public_key
                if packet.get("position"):
                    engine["position"] = packet["position"]
                segment.mesh.hear(engine, packet["rssi"], packet.get("snr") or 0.0, when, place)

    def _credit_relay(self, prefix):
        """The repeater that passed a MeshCore packet on to you is the last hash on its path: credit it, when the hash
        names exactly one node you know."""
        prefix = (prefix or "").lower()
        if not prefix:
            return
        found = [n for (network, _), n in self.nodes.items() if network == MESHCORE and n.public_key and
                 n.public_key.startswith(prefix)]
        if len(found) == 1:
            found[0].relayed += 1

    # Raw frames
    def keyring(self):
        """The channel keys tried on raw frames: each protocol's public default keys (inside the decoder), the keys you
        added on the Capture tab, and the channels of every radio plugged in. {"meshtastic": [...], "meshcore": [...]}
        of {"name", "key" (bytes)}. Never logged."""
        ring = self._keyring
        if ring is not None:
            return ring
        ring = {MESHTASTIC: [], MESHCORE: []}
        seen = set()
        for item in self.user_keys:
            protocol, name = item.get("protocol"), str(item.get("name") or "").strip()
            if protocol not in ring or not name:
                continue
            try:
                key = meshdecode.hashtag_secret(name) if item.get("hashtag") else \
                    meshdecode.key_bytes(item.get("key", ""), protocol)
            except ValueError:
                continue
            if (protocol, name, key) not in seen:
                seen.add((protocol, name, key))
                ring[protocol].append({"name": name[:32], "key": key})
        for radio in list(self.radios.values()):
            for channel in radio.channels.values():
                key = channel.get("key")
                if radio.kind in ring and isinstance(key, bytes) and channel.get("name") and \
                        (radio.kind, channel["name"], key) not in seen:
                    seen.add((radio.kind, channel["name"], key))
                    ring[radio.kind].append({"name": channel["name"][:32], "key": key})
        self._keyring = ring
        return ring

    def keys_changed(self, keys=None):
        """New keys from the Capture tab, or a radio's channels changed: build the ring again on the next frame."""
        if keys is not None:
            self.user_keys = [dict(k) for k in keys if isinstance(k, dict)]
        self._keyring = None

    def heard_raw(self, radio, raw, rssi, snr, channel):
        """A raw frame a radio heard on channel (a lorapipe.Channel, or a profile dict with "protocol"). It is decoded
        with the key ring, put on the map and logged, and the frame itself goes to the PCAP. Returns the packet."""
        profile = channel.profile() if hasattr(channel, "profile") else dict(channel)
        protocol = profile.get("protocol")
        ring = self.keyring()
        result = meshdecode.decode_packet(bytes(raw), {"protocol": protocol}, meshtastic_keys=ring[MESHTASTIC],
                                          meshcore_keys=ring[MESHCORE])
        packet = meshdecode.packet_of(result, rssi, snr, HW_MODELS)
        if not packet.get("network") and protocol in (MESHTASTIC, MESHCORE):
            # A frame that does not parse: kept, counted and named by its header where it has one.
            packet["network"] = protocol
            packet["kind"] = MC_KINDS.get((raw[0] >> 2) & 15, "other") if protocol == MESHCORE and raw else "malformed"
            packet["details"] = [("Frame", "does not parse as %s" % NETWORK_NAMES[protocol])]
        self.decoded[packet.get("status") or "raw"] += 1
        if packet.get("network") == MESHTASTIC and packet.get("node") and radio.kind != MESHTASTIC:
            self._own_heard(packet)
        if packet.get("bad_signature"):
            self.forged += 1
            self.on_change("forged", "A MeshCore advert with a forged signature")
        self.heard(radio, packet, {"raw": bytes(raw), "profile": profile})
        if packet.get("text") and radio.kind == LORAPIPE and packet.get("to") in ("broadcast", ""):
            self._overheard(radio, packet)
        return packet

    def _own_heard(self, packet):
        """A frame of your own Meshtastic radio, heard again by a LoRaPipe radio: a node passed your message on."""
        try:
            pid = int(packet.get("packet_id") or "0", 16)
        except ValueError:
            return
        for other in list(self.radios.values()):
            entry = getattr(other, "pending", {}).get(pid) if other.own == packet["node"] else None
            if entry is not None and (packet.get("hops") or 0) > 0:
                other.relays = getattr(other, "relays", Counter())
                other.relays[pid] += 1
                self.delivery(entry[0], "relayed", "heard relayed ×%d" % other.relays[pid])

    def _overheard(self, radio, packet):
        """Text a LoRaPipe radio decoded on a channel you hold the key to: shown in Messages, once however many
        repeaters pass it on, and never written to the packet log."""
        network = packet["network"]
        who = packet.get("node") or packet.get("sender_prefix") or packet.get("sender") or ""
        mark = (network, who, packet.get("packet_id") or packet["text"])
        if mark in self._heard_texts:
            return
        self._heard_texts.append(mark)
        name = packet.get("sender") or packet.get("name") or self._sender_name(network, packet.get("node"))
        ident = "%s/%s" % (network, packet.get("channel_name") or "?")
        with self._lock:
            conv = self.conv_id(radio, "heard", ident)
            self._add_message({"t": round(self.clock(), 3), "conv": conv, "dir": "in", "from": packet.get("node") or "",
                               "name": name or "", "text": packet["text"][:400], "rssi": packet.get("rssi"),
                               "snr": packet.get("snr"), "hops": packet.get("hops"), "status": "received",
                               "detail": ""})
            self.unread[conv] += 1

    def capture_plan(self):
        """(channels, dwell seconds) for LoRaPipe radios, or None until a region is picked."""
        region = self.capture.get("region")
        if region not in lorapipe.REGIONS:
            return None
        mode = self.capture.get("mode") if self.capture.get("mode") in lorapipe.MODES else "hop"
        chosen = None
        if self.capture.get("channel"):
            try:
                chosen = lorapipe.parse(self.capture["channel"], region)
            except ValueError:
                chosen = None
        if mode == "lock" and chosen is None:
            chosen = lorapipe.default_channel(region)
        plan = lorapipe.hop_list(region, mode, chosen)
        return (plan, lorapipe.dwell(self.capture.get("dwell"))) if plan else None

    def set_capture(self, **settings):
        """New capture settings from the Capture tab (region, mode, channel, dwell): every LoRaPipe radio retunes.
        (True, "") or (False, why not)."""
        new = dict(self.capture)
        new.update({k: v for k, v in settings.items() if k in new})
        if new["region"] and new["region"] not in lorapipe.REGIONS:
            return False, "Unknown region."
        if new["mode"] not in lorapipe.MODES:
            return False, "Unknown capture mode."
        if new["channel"]:
            try:
                new["channel"] = lorapipe.parse(new["channel"], new["region"]).id
            except ValueError as exc:
                return False, str(exc)
        new["dwell"] = lorapipe.dwell(new["dwell"])
        self.capture = new
        plan = self.capture_plan()
        if plan:
            for radio in list(self.radios.values()):
                if radio.kind == LORAPIPE:
                    radio.configure(*plan)
        return True, ""

    def export(self, folder=None):
        """nodes.csv, packets.csv and nodes.kml of this run, in the logs folder's lora-exports. Returns the paths."""
        from . import loraexport
        with self._lock:
            segment = self.segment
            if segment is not None and segment._out is not None:
                segment._out.flush()
            logs = [p for p in self.written if str(p).endswith(".lora.jsonl")]
            if segment is not None:
                logs.append(segment.part)
        return loraexport.export(self.rows(), logs, folder or self.logs / "lora-exports")

    def activity(self, seconds=120, now=None):
        """Packets of the last two minutes, a bar a second: [(rssi of the strongest, count, decoded)]."""
        now = self.clock() if now is None else now
        bars = [[None, 0, 0] for _ in range(seconds)]
        with self._lock:
            for p in reversed(self.packets):
                age = int(now - p["t"])
                if age >= seconds:
                    break
                if age < 0:
                    continue
                bar = bars[seconds - 1 - age]
                bar[1] += 1
                bar[2] += p.get("dec", "decoded") == "decoded" or "dec" not in p
                if bar[0] is None or p["rssi"] > bar[0]:
                    bar[0] = p["rssi"]
        return [tuple(b) for b in bars]

    def hop(self, step=1):
        for radio in list(self.radios.values()):
            if radio.kind == LORAPIPE:
                radio.hop(step)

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
        if any(path.name.endswith(".mesh.json.gz") for path in done):
            self.saved_at = self.clock()
            if self.on_saved is not None:
                try:
                    self.on_saved()
                except Exception:
                    faults.note("Uploading the LoRa log")
        return done

    def save_now(self):
        """Finish the file of what was heard so far, and begin a new one with the next packet. During a wardrive the
        nodes belong to the drive's own file, which its end finishes. Returns the files written."""
        self._follow_drive()
        return self.close_segment() if self._drive is None else []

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
                    "lines": segment.lines if segment is not None else 0,
                    "keeping": len(segment.mesh) if segment is not None else 0, "saved_at": self.saved_at,
                    "driving": self._drive is not None,
                    "unread": self.unread_count(), "messages": len(self.messages),
                    "sticks": [dict(s) for s in self.sticks], "daemon": dict(self.daemon),
                    "hosts": list(self.hosts), "host_errors": dict(self.host_errors),
                    "ports": sorted((dict(r) for r in self.reports.values()), key=lambda r: r["port"])}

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

    def radio(self, real):
        return self.radios.get(real)

    def apply(self, real, **settings):
        """New settings for one radio, from the Radio tab: (True, "") or (False, why not)."""
        radio = self.radios.get(real)
        if radio is None:
            return False, "That radio is not plugged in."
        try:
            radio.apply(**settings)
        except (ValueError, TypeError, OSError) as exc:
            return False, str(exc)
        return True, ""

    # You on the mesh: your name, your channels
    def public_key_of(self, network, prefix):
        """The full public key of a node whose id or key starts with prefix, when exactly one is known."""
        prefix = (prefix or "").lower()
        if not prefix:
            return ""
        with self._lock:
            found = {n.public_key for (net, _), n in self.nodes.items() if net == network and n.public_key and
                     (n.public_key.startswith(prefix) or n.id.startswith(prefix))}
        return found.pop() if len(found) == 1 else ""

    def _act(self, real, method, *args):
        radio = self.radios.get(real)
        if radio is None:
            return False, "That radio is not plugged in."
        if not hasattr(radio, method):
            return False, "%s radios cannot do that." % NETWORK_NAMES.get(radio.kind, "These")
        try:
            getattr(radio, method)(*args)
        except (ValueError, TypeError, OSError) as exc:
            return False, str(exc)
        return True, ""

    def set_identity(self, real, long_name, short_name=""):
        """Your name (and Meshtastic short name) on one radio: (True, "") or (False, why not)."""
        return self._act(real, "set_identity", long_name, short_name)

    def announce(self, real):
        return self._act(real, "announce")

    def set_radio_channel(self, real, index, name, key):
        return self._act(real, "set_channel", index, name, key)

    def remove_radio_channel(self, real, index):
        return self._act(real, "remove_channel", index)

    def channel_key(self, real, index):
        """A channel's key as base64, to share with the people you talk to on it. "" when there is none."""
        radio = self.radios.get(real)
        channel = radio.channels.get(int(index)) if radio is not None else None
        key = channel.get("key") if channel else None
        if not isinstance(key, bytes):
            return ""
        if radio.kind == MESHTASTIC and key == meshdecode.DEFAULT_MESHTASTIC_KEY:
            return "AQ=="
        return meshdecode.key_text(key) if key else ""

    def channel_security(self, real, index):
        """How private a channel of one radio is, in words: "default key", "no encryption", "hashtag", "private
        key"... The key itself never leaves the hub but through channel_key."""
        radio = self.radios.get(real)
        channel = radio.channels.get(int(index)) if radio is not None else None
        key = channel.get("key") if channel else None
        if not isinstance(key, bytes):
            return ""
        if not key:
            return "no encryption"
        if radio.kind == MESHTASTIC:
            if key == meshdecode.DEFAULT_MESHTASTIC_KEY:
                return "default key (anyone on the preset can read it)"
            if len(key) == 16 and key[:-1] == meshdecode.DEFAULT_MESHTASTIC_KEY[:-1]:
                return "simple key (easy to guess)"
            return "private key, AES-%d" % (len(key) * 8)
        if key == meshdecode.PUBLIC_MESHCORE_KEY:
            return "public key (anyone can read it)"
        if channel.get("name", "").startswith("#") and key == meshdecode.hashtag_secret(channel["name"]):
            return "hashtag channel (anyone who knows the name can read it)"
        return "private key"

    def identities(self):
        """Every radio you can message from, with how it calls you: [{"real", "kind", "label", "name", "short",
        "region", "preset", "transmit", "can_name", "max_name", "channels"}]."""
        out = []
        with self._lock:
            radios = [r for r in self.radios.values() if r.kind in (MESHTASTIC, MESHCORE)]
        for radio in sorted(radios, key=lambda r: (r.kind, r.real)):
            cfg = getattr(radio, "lora", None) or {}
            out.append({"real": radio.real, "kind": radio.kind, "label": radio.label, "name": radio.name,
                        "short": getattr(radio, "short", ""), "own": radio.own or "",
                        "region": cfg.get("region", "") if radio.kind == MESHTASTIC else "",
                        "region_code": cfg.get("region_code"), "preset": cfg.get("preset", ""),
                        "preset_code": cfg.get("preset_code"),
                        "transmit": radio.transmit, "settings": radio.settings, "ready": bool(radio.own),
                        "max_name": MT_LONG_NAME_BYTES if radio.kind == MESHTASTIC else MC_NAME_BYTES,
                        "channels": radio.channel_list(), "free": radio.free_slot() if hasattr(radio, "free_slot")
                        else None, "notice": radio.notice})
        return out

    # Messages
    MESSAGE_LIMIT = 3000
    ORDER = {"sending": 0, "sent": 1, "relayed": 2, "heard": 3, "unconfirmed": 3, "delivered": 4, "failed": 4,
             "received": 4}

    @staticmethod
    def conv_id(radio, kind, ident):
        """A conversation: the network, the radio's own node id (so it is the same radio after a replug), channel
        or direct, and the channel index or the other node."""
        return "%s:%s:%s:%s" % (radio.kind, radio.own or radio.real, kind, ident)

    @staticmethod
    def parse_conv(conv):
        parts = str(conv).split(":", 3)
        if len(parts) != 4 or parts[0] not in NETWORK_NAMES or parts[2] not in ("channel", "direct", "heard"):
            return None
        return parts

    def _radio_for(self, network, own):
        for radio in self.radios.values():
            if radio.kind == network and (radio.own or radio.real) == own:
                return radio
        return None

    def _sender_name(self, network, who):
        if not who:
            return ""
        node = self.nodes.get((network, who))
        if node is None and network == MESHCORE:
            node = next((n for n in self.nodes.values() if n.network == MESHCORE and
                         (n.public_key.startswith(who) or n.id.startswith(who))), None)
        return (node.name or node.short) if node is not None else ""

    def _add_message(self, message):
        self._msg_seq += 1
        message["id"] = self._msg_seq
        self.messages.append(message)
        if len(self.messages) > self.MESSAGE_LIMIT:
            del self.messages[:len(self.messages) - self.MESSAGE_LIMIT]
        self._msg_dirty = True
        return message

    def message_in(self, radio, kind, ident, who, name, text, rssi, snr, hops):
        """A message the radio received for you or on one of its channels."""
        with self._lock:
            conv = self.conv_id(radio, kind, ident)
            name = name or self._sender_name(radio.kind, who)
            self._add_message({"t": round(self.clock(), 3), "conv": conv, "dir": "in", "from": who, "name": name,
                               "text": text, "rssi": rssi, "snr": snr, "hops": hops, "status": "received",
                               "detail": ""})
            self.unread[conv] += 1
        self.on_change("message", "%s: %s" % (name or who or "LoRa", text[:60]))

    def send(self, conv, text):
        """Send a message on a conversation, from the Messages tab: (True, "") or (False, why not)."""
        parts = self.parse_conv(conv)
        if parts is None:
            return False, "Pick a channel or a node to message."
        network, own, kind, ident = parts
        if kind == "heard":
            return False, "This channel was overheard by a radio that only listens."
        text = (text or "").strip()
        if not text:
            return False, "Type a message first."
        with self._lock:
            radio = self._radio_for(network, own)
        if radio is None:
            return False, "That radio is not plugged in."
        room = radio.text_room(kind) if hasattr(radio, "text_room") else MT_TEXT_BYTES
        size = len(text.encode("utf-8"))
        if size > room:
            return False, "Too long: %d of %d bytes." % (size, room)
        ok, why = radio.can_send(kind, ident)
        if not ok:
            return False, why
        with self._lock:
            message = self._add_message({"t": round(self.clock(), 3), "conv": conv, "dir": "out",
                                         "from": radio.own or "", "name": radio.name or "You", "text": text,
                                         "rssi": None, "snr": None, "hops": None, "status": "sending",
                                         "detail": ""})
        try:
            radio.send_text(message["id"], kind, ident, text)
        except (ValueError, OSError) as exc:
            self.delivery(message["id"], "failed", str(exc))
            return False, str(exc)
        return True, ""

    def delivery(self, token, status, detail=""):
        """What became of a message you sent. A later word never takes back a better one."""
        with self._lock:
            for message in reversed(self.messages):
                if message["id"] == token and message["dir"] == "out":
                    old = message["status"]
                    if old in ("delivered", "heard") and status in ("relayed", "sent", "unconfirmed", "failed"):
                        return
                    if self.ORDER.get(status, 0) < self.ORDER.get(old, 0) and status != "failed":
                        return
                    message["status"], message["detail"] = status, detail
                    self._msg_dirty = True
                    return

    def thread(self, conv, limit=500):
        with self._lock:
            return [dict(m) for m in self.messages if m["conv"] == conv][-limit:]

    def unread_count(self):
        """Messages for you or on your channels not read yet. What a listen-only radio overheard is not counted: it
        has its own count in the list."""
        with self._lock:
            return sum(n for conv, n in self.unread.items() if ":heard:" not in conv)

    def mark_read(self, conv):
        with self._lock:
            self.unread.pop(conv, None)

    def open_direct(self, network, node_id):
        """The conversation with one node, through the radio that knows it best. (conv, None) or (None, why not)."""
        with self._lock:
            node = self.nodes.get((network, node_id))
            radios = [r for r in self.radios.values() if r.kind == network and r.own]
            if node is not None:
                radios.sort(key=lambda r: r.real not in node.radios)
            if not radios:
                return None, "Plug in a %s radio to message this node." % NETWORK_NAMES.get(network, "LoRa")
            radio = radios[0]
            ident = node_id
            if network == MESHCORE:
                ident = (node.public_key if node is not None and node.public_key else node_id)[:12]
            conv = self.conv_id(radio, "direct", ident)
            name = (node.name or node.short) if node is not None else ""
            self.opened[conv] = name or ("!" + node_id if network == MESHTASTIC else node_id[:8])
            return conv, None

    def conversations(self):
        """Every conversation: each plugged-in radio's channels, then the direct ones, newest first."""
        with self._lock:
            out, seen = [], set()
            last, count, preview = {}, Counter(), {}
            for m in self.messages:
                last[m["conv"]] = m["t"]
                count[m["conv"]] += 1
                preview[m["conv"]] = m
            radios = sorted((r for r in self.radios.values() if r.own), key=lambda r: (r.kind, r.real))
            for radio in radios:
                for channel in radio.channel_list():
                    conv = self.conv_id(radio, "channel", channel["index"])
                    seen.add(conv)
                    ok, why = radio.can_send("channel", str(channel["index"]))
                    name = channel["name"] or "Channel %d" % channel["index"]
                    out.append({"id": conv, "kind": "channel", "label": name if name.startswith("#") else "# " + name,
                                "network": radio.kind, "radio": radio.label, "live": True, "can_send": ok,
                                "why": why, "unread": self.unread.get(conv, 0), "last": last.get(conv),
                                "count": count.get(conv, 0), "room": self._room(radio, "channel"),
                                "index": channel["index"], "real": radio.real,
                                "preview": self._preview(preview.get(conv))})
            directs = [c for c in set(last) | set(self.opened) if c not in seen]
            for conv in directs:
                parts = self.parse_conv(conv)
                if parts is None:
                    continue
                network, own, kind, ident = parts
                radio = self._radio_for(network, own)
                if kind == "direct":
                    label = self.opened.get(conv) or self._sender_name(network, ident) or \
                        ("!" + ident if network == MESHTASTIC else ident[:8])
                    label = "@ " + label
                elif kind == "heard":
                    # "<network>/<channel name>": a channel a LoRaPipe radio overheard
                    heard_net, _, name = ident.partition("/")
                    network = heard_net if heard_net in NETWORK_NAMES else network
                    name = name or "channel"
                    label = name if name.startswith("#") else "# " + name
                else:
                    label = "# channel %s" % ident
                if kind == "heard":
                    ok, why = False, ("Overheard by a radio that only listens. To talk on this channel, add it to "
                                      "your Meshtastic or MeshCore radio under Channels.")
                elif radio is not None:
                    ok, why = radio.can_send(kind, ident)
                else:
                    ok, why = False, "That radio is not plugged in."
                out.append({"id": conv, "kind": kind, "label": label, "network": network,
                            "radio": radio.label if radio is not None else "radio not plugged in",
                            "live": radio is not None, "can_send": ok, "why": why,
                            "unread": self.unread.get(conv, 0), "last": last.get(conv),
                            "count": count.get(conv, 0), "room": self._room(radio, kind),
                            "index": None, "real": radio.real if radio is not None else "",
                            "preview": self._preview(preview.get(conv))})
            channels = [c for c in out if c["kind"] == "channel" and c["live"]]
            rest = sorted((c for c in out if c not in channels), key=lambda c: -(c["last"] or 9e12))
            return channels + rest

    @staticmethod
    def _preview(message):
        """The last line of a conversation, for the list: (who, text, when)."""
        if message is None:
            return None
        who = "You" if message["dir"] == "out" else (message.get("name") or message.get("from") or "")[:24]
        return who, " ".join(message["text"].split())[:90], message["t"]

    def forget_conversation(self, conv):
        """Delete a direct or overheard conversation from this computer. A radio's channel stays (remove it under
        Channels); its messages go."""
        parts = self.parse_conv(conv)
        if parts is None:
            return False
        with self._lock:
            self.messages = [m for m in self.messages if m["conv"] != conv]
            self.unread.pop(conv, None)
            self.opened.pop(conv, None)
            self._msg_dirty = True
        return True

    @staticmethod
    def _room(radio, kind):
        if radio is None:
            return MT_TEXT_BYTES
        return radio.text_room(kind) if hasattr(radio, "text_room") else MT_TEXT_BYTES

    def _load_messages(self):
        if self.messages_path is None:
            return
        try:
            data = json.loads(self.messages_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            return
        keep = []
        for m in data["messages"][-self.MESSAGE_LIMIT:]:
            if isinstance(m, dict) and isinstance(m.get("text"), str) and self.parse_conv(m.get("conv")) and \
                    isinstance(m.get("t"), (int, float)) and m.get("dir") in ("in", "out"):
                m = {k: m.get(k) for k in ("t", "conv", "dir", "from", "name", "text", "rssi", "snr", "hops",
                                           "status", "detail")}
                if m["status"] == "sending":
                    m["status"], m["detail"] = "unconfirmed", "the app closed before the radio answered"
                keep.append(m)
        for m in keep:
            self._msg_seq += 1
            m["id"] = self._msg_seq
        self.messages = keep

    def save_messages(self, force=False):
        """Write the conversations, at most every few seconds, readable by you only."""
        if self.messages_path is None or not self._msg_dirty:
            return
        if not force and time.monotonic() - self._msg_saved < 3.0:
            return
        with self._lock:
            data = {"format": "quartermaster-lora-messages-1", "messages":
                    [{k: v for k, v in m.items() if k != "id"} for m in self.messages]}
            self._msg_dirty = False
        self._msg_saved = time.monotonic()
        try:
            self.messages_path.parent.mkdir(parents=True, exist_ok=True)
            part = self.messages_path.with_name("." + self.messages_path.name + ".part")
            fd = os.open(str(part), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(data, out, ensure_ascii=False, separators=(",", ":"))
            os.replace(part, self.messages_path)
        except OSError:
            self._msg_dirty = True
            faults.note("Saving LoRa messages")

    def clear_messages(self, conv=None):
        with self._lock:
            self.messages = [m for m in self.messages if conv is not None and m["conv"] != conv]
            if conv is None:
                self.unread.clear()
            else:
                self.unread.pop(conv, None)
            self._msg_dirty = True
        self.save_messages(force=True)


class DemoRadio(Radio):
    """The demo's radio: a Meshtastic node with two channels whose messages get through a moment later."""

    kind = MESHTASTIC

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.state, self.own = LISTENING, "0de0c0de"
        self.lora = {"region": "US", "preset": "LongFast", "transmit": True, "region_code": 1, "preset_code": 0,
                     "hop_limit": 3, "tx_power": 0, "raw": b""}
        self.settings, self.transmit = "US · LongFast", True
        self.channels = {0: {"index": 0, "name": "LongFast", "role": 1, "key": meshdecode.DEFAULT_MESHTASTIC_KEY},
                         1: {"index": 1, "name": "Town", "role": 2, "key": bytes(range(16, 32))}}
        self.firmware = "2.7.15 (demo)"
        self.short = "QMD"
        self._later = []

    def set_identity(self, long_name, short_name):
        long_name, short_name = (long_name or "").strip(), (short_name or "").strip()
        if not long_name or len(long_name.encode("utf-8")) > MT_LONG_NAME_BYTES:
            raise ValueError("Your name must be 1 to %d bytes." % MT_LONG_NAME_BYTES)
        if not short_name or len(short_name.encode("utf-8")) > MT_SHORT_NAME_BYTES:
            raise ValueError("The short name must be 1 to 4 letters.")
        self.name, self.short = long_name, short_name
        self.notice = "Name saved on the radio. It tells the mesh when it next announces itself."

    def set_channel(self, index, name, key):
        if not 1 <= int(index) <= 7:
            raise ValueError("Meshtastic radios have 7 channel slots besides the primary one.")
        name = (name or "").strip()
        if not name or len(name.encode("utf-8")) > MT_CHANNEL_NAME_BYTES:
            raise ValueError("A channel name is 1 to %d bytes." % MT_CHANNEL_NAME_BYTES)
        self.channels[int(index)] = {"index": int(index), "name": name, "role": 2,
                                     "key": meshdecode.decode._key_bytes(bytes(key), MESHTASTIC) if key else b""}
        self.hub.keys_changed()
        self.notice = "Channel %s saved on the radio." % name

    def remove_channel(self, index):
        if not 1 <= int(index) <= 7:
            raise ValueError("The primary channel cannot be removed.")
        self.channels.pop(int(index), None)
        self.hub.keys_changed()

    def free_slot(self):
        return next((i for i in range(1, 8) if i not in self.channels), None)

    def can_send(self, kind="channel", ident=None):
        if not self.lora["transmit"]:
            return False, "Transmit is off in the radio's settings. Turn it on on the Radio tab to send."
        return True, ""

    def send_text(self, token, kind, ident, text):
        self._later.append((time.monotonic() + 1.5, token, "heard" if kind == "channel" else "delivered"))
        return token

    def settle(self, rnd):
        now = time.monotonic()
        for item in list(self._later):
            if now >= item[0]:
                self._later.remove(item)
                self.hub.delivery(item[1], "sent")
                self.hub.delivery(item[1], item[2])

    def apply(self, region=None, preset=None, transmit=None):
        if preset is not None:
            self.lora.update(preset_code=preset, preset=PRESETS[preset])
            self.channels[0]["name"] = PRESETS[preset]
        if region is not None:
            self.lora.update(region_code=region, region=REGIONS[region])
        if transmit is not None:
            self.lora["transmit"] = self.transmit = bool(transmit)
        self.settings = "%s · %s" % (self.lora["region"], self.lora["preset"])
        self.notice = "Settings sent. The radio may restart to use them."


class DemoCore(Radio):
    """The demo's MeshCore companion: Public and a hashtag channel, a name, and adverts when you ask."""

    kind = MESHCORE

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.state, self.own = LISTENING, "c0ffee11d00d4b1d"
        self.public_key = self.own + "5a" * 24
        self.name = "QM Rover"
        self.model = "Elecrow ThinkNode M1 (demo)"
        self.radio = {"freq": 910.525, "bw": 62.5, "sf": 7, "cr": 5}
        self.settings, self.transmit = "910.525 MHz · 62.5 kHz · SF7 · CR4/5", True
        self.firmware = "v1.11.0 (demo)"
        self.channels = {0: {"index": 0, "name": "Public", "role": 1, "key": meshdecode.PUBLIC_MESHCORE_KEY},
                         1: {"index": 1, "name": "#wardrive", "role": 2,
                             "key": meshdecode.hashtag_secret("#wardrive")}}
        self.max_channels = 8
        self.adverts = 0
        self._later = []

    def can_send(self, kind="channel", ident=None):
        if kind == "channel" and ident is not None and (not str(ident).isdigit() or int(ident) not in self.channels):
            return False, "The radio no longer has that channel."
        return True, ""

    def text_room(self, kind):
        if kind == "channel":
            return max(20, MC_TEXT_BYTES - len(self.name.encode("utf-8")) - 2)
        return MC_TEXT_BYTES

    def send_text(self, token, kind, ident, text):
        self._later.append((time.monotonic() + 1.5, token, "heard" if kind == "channel" else "delivered"))
        return token

    settle = DemoRadio.settle

    def set_identity(self, long_name, short_name=None):
        name = (long_name or "").strip()
        if not name or len(name.encode("utf-8")) > MC_NAME_BYTES:
            raise ValueError("Your MeshCore name must be 1 to %d bytes." % MC_NAME_BYTES)
        self.name = name
        self.announce()

    def announce(self, flood=True):
        self.adverts += 1
        self.notice = "Advert sent: nodes in reach now know you as %s." % self.name

    def set_channel(self, index, name, key):
        if not 0 <= int(index) < self.max_channels:
            raise ValueError("This radio has channel slots 0 to %d." % (self.max_channels - 1))
        name = (name or "").strip()
        if not name or len(name.encode("utf-8")) > MC_CHANNEL_NAME_BYTES:
            raise ValueError("A channel name is 1 to %d bytes." % MC_CHANNEL_NAME_BYTES)
        if len(key) != 16:
            raise ValueError("MeshCore channel keys are 16 bytes.")
        self.channels[int(index)] = {"index": int(index), "name": name, "role": 2, "key": bytes(key)}
        self.hub.keys_changed()

    def remove_channel(self, index):
        if int(index) == 0:
            raise ValueError("Public, the first channel, stays.")
        self.channels.pop(int(index), None)
        self.hub.keys_changed()

    def free_slot(self):
        return next((i for i in range(1, self.max_channels) if i not in self.channels), None)

    def apply(self, freq=None, bw=None, sf=None, cr=None):
        self.radio.update({k: v for k, v in (("freq", freq), ("bw", bw), ("sf", sf), ("cr", cr)) if v is not None})
        r = self.radio
        self.settings = "%.3f MHz · %g kHz · SF%d · CR4/%d" % (r["freq"], r["bw"], r["sf"], r["cr"])
        self.notice = "Settings sent."


class DemoPipe(LoRaPipeRadio):
    """The demo's LoRaPipe radio: real frames of a made-up neighbourhood, on whatever channel the plan says."""

    def __init__(self, hub, base, seed=11):
        super().__init__("/dev/demo-pipe", "/dev/ttyACM8", None, hub, "Heltec V3 (demo)", "v1.9.1 (Build: demo)")
        from .meshdecode import synth
        self.synth = synth.Synth(random.Random(seed), base)
        self.state = LISTENING

    def _tune(self, channel):
        now = time.monotonic()
        if channel is not self.channel or now >= self.hop_at:
            self.hop_started, self.hop_at = now, now + self.dwell
        self.channel, self.renew_at = channel, now + lorapipe.RENEW_SECONDS
        self.retunes += 1
        self.settings = "%s · %s" % (channel.id, channel.settings)

    def tick(self, rnd):
        """One step of the demo: hop when it is time, and now and then a frame."""
        if not self.plan:
            want = self.hub.capture_plan()
            if not want:
                return
            self.plan, self.dwell = want
            self._tune(self.plan[0])
        want, self._want = self._want, None
        if want is not None:
            self.plan, self.dwell = want
            self.index = 0
            self._tune(self.plan[0])
        step, self._hop = self._hop, 0
        if (step or time.monotonic() >= self.hop_at) and len(self.plan) > 1:
            self.index = (self.index + (step or 1)) % len(self.plan)
            self._tune(self.plan[self.index])
        channel = self.channel
        if channel.protocol not in (MESHTASTIC, MESHCORE) or rnd.random() > 0.8:
            return
        label = next((p[1] for p in lorapipe.PRESETS if channel.id.endswith("-" + p[0])), "LongFast")
        raw = self.synth.next(channel.protocol, label if channel.protocol == MESHTASTIC else "")
        rssi = float(rnd.randint(-124, -78))
        count = self.counts.setdefault(channel.id, {"packets": 0, "decoded": 0, "last": None, "best": None})
        count["packets"] += 1
        count["last"] = time.time()
        count["best"] = rssi if count["best"] is None else max(count["best"], rssi)
        self.packets += 1
        packet = self.hub.heard_raw(self, raw, rssi, round(rnd.uniform(-14, 9), 2), channel)
        if packet.get("status") == "decoded":
            count["decoded"] += 1


class DemoLora:
    """A made-up town mesh for the demo and the pictures: nodes around the demo streets, heard as the car passes."""

    NAMES = (("Water Tower", "WTR", "ROUTER"), ("Hilltop Relay", "HILL", "ROUTER"), ("Sam's T-Echo", "SAM", "CLIENT"),
             ("Library Roof", "LIB", "ROUTER_LATE"), ("Bike Tracker", "BIKE", "TRACKER"), ("KD8QM Base", "KD8", "CLIENT"),
             ("Garden Sensor", "GRDN", "SENSOR"), ("Fire Stn 4", "FS4", "ROUTER"), ("Corner Cafe", "CAFE", "CLIENT"),
             ("Ridge Repeater", "", "REPEATER"), ("North Room", "", "ROOM_SERVER"), ("Jo's Companion", "", "COMPANION"))

    def __init__(self, hub, gps, seed=7, pipe=True, core=True):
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
        self.radio = DemoRadio("/dev/demo", "/dev/ttyACM9", None, hub, "Heltec V3 (demo)")
        self.radio.model = "Heltec V3 (demo)"
        self.radio.name = "Quartermaster demo"
        hub.radios[self.radio.real] = self.radio
        self.core = None
        if core:
            self.core = DemoCore("/dev/demo-core", "/dev/ttyACM7", None, hub, "ThinkNode M1 (demo)")
            hub.radios[self.core.real] = self.core
        self._stop = threading.Event()
        self._rnd = rnd
        self.pipe = None
        if pipe:
            self.pipe = DemoPipe(hub, (sum(lats) / len(lats), sum(lons) / len(lons)))
            hub.radios[self.pipe.real] = self.pipe
            if not hub.capture.get("region"):
                hub.capture["region"] = "US"
        for node in self.nodes[:3]:
            info = dict(node, last_heard=time.time() - 3600)
            if node["shares"]:
                info["position"] = node["at"]
            hub.known(self.radio, info)
        self._steps = 0
        if not hub.messages:
            # A conversation to show: the town's channel, a little earlier.
            for ago_s, who, text in ((900, 0, "Water tower relay is back up after the storm."),
                                     (640, 2, "Anyone on LongFast near the library tonight?"),
                                     (300, 1, "Hilltop hears you at -96. Good copy.")):
                node = self.nodes[who]
                conv = hub.conv_id(self.radio, "channel", 0)
                with hub._lock:
                    hub._add_message({"t": round(time.time() - ago_s, 3), "conv": conv, "dir": "in",
                                      "from": node["node"], "name": node["name"], "text": text, "rssi": -101.0,
                                      "snr": 2.5, "hops": 1, "status": "received", "detail": ""})
                    hub._msg_dirty = False
            if self.core is not None:
                jo = self.nodes[11]
                conv = hub.conv_id(self.core, "channel", 1)
                with hub._lock:
                    hub._add_message({"t": round(time.time() - 420, 3), "conv": conv, "dir": "in", "from": jo["node"],
                                      "name": jo["name"], "text": "Ridge repeater is busy tonight, 40 adverts an hour.",
                                      "rssi": -104.0, "snr": 1.25, "hops": 2, "status": "received", "detail": ""})
                    hub._msg_dirty = False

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
        self._steps += 1
        self.radio.settle(self._rnd)
        if self.core is not None:
            self.core.settle(self._rnd)
        if self.pipe is not None:
            for _ in range(2):
                self.pipe.tick(self._rnd)
        if self._steps % 40 == 0:
            node = self._rnd.choice([n for n in self.nodes if n["network"] == MESHTASTIC])
            text = self._rnd.choice(("Heading out on the north loop.", "Copy, signal is solid here.",
                                     "Battery at 80%, all good.", "Anyone hearing the ridge repeater?"))
            self.hub.message_in(self.radio, "channel", "0", node["node"], node["name"], text, -99.0, 3.0, 1)

    def _run(self):
        while not self._stop.wait(1.5):
            self.step()
