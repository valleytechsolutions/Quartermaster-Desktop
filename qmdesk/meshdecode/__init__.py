"""Raw LoRa frames, decoded: Meshtastic and MeshCore, the way Kismet's LoRaPipe source and LORA Tunnel read them.

decode.py, mt_apps.py, mt_names.py and loratap.py come from LORA Tunnel for the CardputerZero (copyright 2026
Valleytech Solutions, MIT). This module turns what they return into the packet the LoRa hub keeps, and holds the
key helpers the Keys card uses. No Qt here.

Keys never leave this module's callers in a log, an export or an error: decode results carry the channel's name only.
"""

import base64
import hashlib
import os

from . import decode as _decode, mt_names
from .decode import DEFAULT_MESHTASTIC_KEY, PUBLIC_MESHCORE_KEY, MT_CHANNELS, decode_packet  # noqa: F401

# The hub's packet kinds (lora.PORTS words) for LORA Tunnel's port and payload names.
MT_KINDS = {"text": "text", "compressed_text": "text", "position": "position", "nodeinfo": "nodeinfo",
            "routing": "routing", "admin": "admin", "waypoint": "waypoint", "detection": "detection",
            "alert": "alert", "reply": "reply", "paxcounter": "paxcounter", "serial": "serial",
            "store_forward": "store_forward", "range_test": "range_test", "telemetry": "telemetry",
            "traceroute": "traceroute", "neighborinfo": "neighbors", "map_report": "map_report", "atak": "atak",
            "atak_v2": "atak", "atak_forwarder": "atak", "audio": "audio", "remote_hardware": "remote_hardware",
            "key_verification": "key_verification", "private": "private"}
MC_KINDS = {"request": "request", "response": "response", "text": "direct_text", "ack": "ack", "advert": "advert",
            "group_text": "group_text", "group_data": "group_data", "anon_request": "login", "path": "path",
            "trace": "trace", "multipart": "multipart", "control": "discover", "raw_custom": "custom"}
TEXT_KINDS = {"text", "detection", "alert", "reply", "range_test", "group_text"}
MAX_KEYS = 32
__all__ = ["DEFAULT_MESHTASTIC_KEY", "PUBLIC_MESHCORE_KEY", "MT_CHANNELS", "decode_packet", "packet_of",
           "data_details", "hashtag_secret", "key_bytes", "key_text", "new_key"]


def hashtag_secret(name):
    """A MeshCore hashtag channel's secret: the first 16 bytes of SHA-256 of its name, # included."""
    name = name.strip()
    if not name.startswith("#"):
        name = "#" + name
    return hashlib.sha256(name.encode("utf-8")).digest()[:16]


def key_bytes(text, protocol):
    """A channel key typed or pasted as base64 (or hex), as bytes. Meshtastic's one-byte shorthand ("AQ==" is the
    default key, 2..10 its simple variants) and "none" are understood. ValueError for anything else."""
    text = (text or "").strip()
    if protocol == "meshtastic" and text.lower() in ("", "none", "0", "aa=="):
        return b""
    raw = None
    if len(text) in (32, 64) and all(c in "0123456789abcdefABCDEF" for c in text):
        raw = bytes.fromhex(text)
    else:
        try:
            raw = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        except (ValueError, TypeError):
            try:
                raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            except (ValueError, TypeError):
                raise ValueError("That key is not base64 or hex.") from None
    if protocol == "meshtastic" and len(raw) == 1:
        return _decode._key_bytes(raw, "meshtastic")
    if len(raw) not in (16, 32):
        raise ValueError("A key is 16 or 32 bytes (AES-128 or AES-256); that one is %d." % len(raw))
    if protocol == "meshcore" and len(raw) != 16:
        raise ValueError("MeshCore channel keys are 16 bytes.")
    return raw


def key_text(raw):
    return base64.b64encode(bytes(raw)).decode("ascii")


def new_key(size=16):
    return os.urandom(size)


def _node_of(source):
    return source[1:] if isinstance(source, str) and source.startswith("!") else source


def _role(value):
    if isinstance(value, int):
        return mt_names.ROLES.get(value, "")
    return (value or "").upper()


def _place(pos):
    if not isinstance(pos, dict):
        return None
    lat, lon = pos.get("latitude"), pos.get("longitude")
    if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    return round(lat, 7), round(lon, 7)


def packet_of(result, rssi, snr, hw_names=None):
    """The hub's packet for one decode_packet result: network, node, kind, to, hops and what the node said of itself,
    plus "details" lines for the packet inspector, "text" (kept in memory only) and "channel_name"."""
    protocol = result.get("protocol")
    status = result.get("decode_status", "")
    out = {"rssi": rssi, "snr": snr, "via_mqtt": bool(result.get("via_mqtt")), "status": status, "node": "",
           "to": "", "channel": None, "hops": None}
    details = list(result.get("details") or ())
    if protocol == "meshtastic":
        out["network"] = "meshtastic"
        out["node"] = _node_of(result.get("source_id", ""))
        dest = result.get("destination_id", "")
        out["to"] = "broadcast" if dest == "!ffffffff" else _node_of(dest)
        start, limit = result.get("hop_start") or 0, result.get("hop_limit") or 0
        out["hops"] = start - limit if start and start >= limit else None
        out["packet_id"] = result.get("packet_id")
        out["channel_hash"] = result.get("channel_hash")
        if status == "decoded":
            out["kind"] = MT_KINDS.get(result.get("port_name", ""), "other")
            out["channel_name"] = result.get("channel_name", "")
            if result.get("name"):
                out["name"] = result["name"][:40]
            if result.get("short_name"):
                out["short"] = result["short_name"][:8]
            if result.get("port_name") == "nodeinfo":
                out["role"] = _role(result.get("role"))
                model = result.get("hardware_model")
                if model is not None:
                    out["hw"] = (hw_names or {}).get(model) or result.get("hardware_name", "")
                if result.get("public_key"):
                    out["public_key"] = result["public_key"]
            report = result.get("map_report") or {}
            if report:
                out["role"] = (report.get("node_type") or "").upper()
                if report.get("hardware_model") is not None:
                    out["hw"] = (hw_names or {}).get(report["hardware_model"]) or report.get("hardware_name", "")
                for key in ("firmware_version", "region", "modem_preset"):
                    if report.get(key):
                        out[key] = report[key]
            place = _place(result.get("node_position"))
            if place:
                out["position"] = place
                if result["node_position"].get("altitude_m") is not None:
                    out["altitude"] = result["node_position"]["altitude_m"]
            metrics = result.get("telemetry") or {}
            if metrics.get("battery_percent") is not None and 0 <= metrics["battery_percent"] <= 101:
                out["battery"] = min(int(metrics["battery_percent"]), 100)
            if metrics.get("voltage") is not None and 0 < metrics["voltage"] < 30:
                out["voltage"] = round(metrics["voltage"], 2)
            if metrics.get("temperature_c") is not None and -60 < metrics["temperature_c"] < 90:
                out["temperature"] = round(metrics["temperature_c"], 1)
            if metrics:
                out["telemetry"] = metrics
            if result.get("neighbors"):
                out["neighbors"] = [n["id"][1:] for n in result["neighbors"] if n.get("id")]
            if result.get("text") is not None and out["kind"] in TEXT_KINDS | {"store_forward"}:
                out["text"] = result["text"]
                out["length"] = len(result["text"].encode("utf-8"))
            if result.get("reaction_to"):
                out["reaction_to"] = result["reaction_to"]
        else:
            out["kind"] = "encrypted"
            details.insert(0, ("Encrypted", "on a channel whose key you do not have (hash 0x%02x)"
                               % (result.get("channel_hash") or 0)))
    elif protocol == "meshcore":
        out["network"] = "meshcore"
        out["kind"] = MC_KINDS.get(result.get("payload_name", ""), "other")
        out["hops"] = result.get("hop_count")
        out["route"] = result.get("route_name", "")
        path = result.get("path_hex", "")
        size = result.get("path_hash_size") or 1
        out["path"] = [path[i:i + 2 * size] for i in range(0, len(path), 2 * size)] if out["kind"] != "trace" else []
        if result.get("payload_name") == "advert":
            if status == "decoded":
                key = result.get("public_key", "")
                out["node"] = key[:16]
                out["public_key"] = key
                out["role"] = (result.get("node_type") or "").upper()
                if result.get("name"):
                    out["name"] = result["name"][:32]
                place = _place(result.get("node_position"))
                if place:
                    out["position"] = place
                details.insert(0, ("Advert", "signed by %s…" % key[:16]))
            elif status == "signature_invalid":
                out["bad_signature"] = True
                details.insert(0, ("Advert", "signature does NOT match its key: forged or corrupt"))
            else:
                details.insert(0, ("Advert", "signature not checked (no Ed25519 provider)"))
        elif result.get("payload_name") in ("group_text", "group_data"):
            if status == "decoded":
                out["channel_name"] = result.get("channel_name", "")
                text = result.get("text")
                if text is not None:
                    name, sep, rest = text.partition(": ")
                    if sep and 0 < len(name) <= 32:
                        out["sender"], text = name.strip(), rest
                    out["text"] = text
                    out["length"] = len(text.encode("utf-8"))
                if result.get("sender_prefix"):
                    out["sender_prefix"] = result["sender_prefix"]
            else:
                details.insert(0, ("Group", "on a channel whose key you do not have (hash 0x%02x)"
                                   % (result.get("channel_hash") or 0)))
        elif result.get("discovered_key"):
            key = result["discovered_key"]
            if len(key) == 64:
                out["node"] = key[:16]
                out["public_key"] = key
                out["role"] = (result.get("node_type") or "").upper()
        elif result.get("sender_public_key"):
            out["sender_key"] = result["sender_public_key"]
        if result.get("source_hash"):
            out["source_hash"] = result["source_hash"]
        if result.get("destination_hash"):
            out["dest_hash"] = result["destination_hash"]
    else:
        out["network"] = ""
        out["kind"] = "lora"
    out["details"] = details
    return out


def data_details(plain, source=None, dest=None):
    """LORA Tunnel's reading of a Meshtastic Data body a companion radio passed on already decrypted: the result
    dict (port_name, details and every field), or {} when it does not parse."""
    try:
        return _decode._decode_mt_data(bytes(plain), {"source_name": "!%08x" % source if source else "?",
                                                      "destination_name": "^all" if dest in (None, 0xFFFFFFFF)
                                                      else "!%08x" % dest})
    except Exception:
        return {}
