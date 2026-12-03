"""LoRa exports, as LORA Tunnel makes them: nodes.csv, packets.csv and a Google Earth nodes.kml. No Qt here.

nodes.csv: every node heard this run, with its names, kind, hardware, firmware, best signal, the place it gave of
itself and the place you heard it strongest from. packets.csv: every packet of this run's LoRa logs (the
.lora.jsonl files), one row each. nodes.kml: each node where it says it is, and where you heard it best from.
Message text and channel keys are never written: the logs these come from never hold them.
"""

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from xml.sax.saxutils import escape

NODE_FIELDS = ["network", "node_id", "name", "short_name", "role", "hardware", "firmware", "first_seen_utc",
               "last_seen_utc", "packets", "best_rssi_dbm", "best_snr_db", "min_hops", "battery_percent",
               "voltage", "advertised_lat", "advertised_lon", "heard_best_lat", "heard_best_lon", "public_key"]
PACKET_FIELDS = ["time_utc", "channel", "frequency_hz", "network", "node_id", "name", "kind", "decode", "to",
                 "hops", "rssi_dbm", "snr_db", "receiver_lat", "receiver_lon", "node_lat", "node_lon", "bytes"]


def _iso(stamp):
    try:
        return datetime.fromtimestamp(float(stamp), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _blank(value):
    return "" if value is None else value


def node_rows(rows):
    out = []
    for r in sorted(rows, key=lambda r: -(r.get("last") or r.get("known") or 0)):
        position, best = r.get("position"), r.get("strongest")
        out.append({"network": r["network"], "node_id": r["id"], "name": r.get("name", ""),
                    "short_name": r.get("short", ""), "role": r.get("role", ""), "hardware": r.get("hw", ""),
                    "firmware": r.get("firmware", ""), "first_seen_utc": _iso(r.get("first")),
                    "last_seen_utc": _iso(r.get("last") or r.get("known")), "packets": r.get("packets", 0),
                    "best_rssi_dbm": _blank(r.get("best_rssi")), "best_snr_db": _blank(r.get("best_snr")),
                    "min_hops": _blank(r.get("min_hops")), "battery_percent": _blank(r.get("battery")),
                    "voltage": _blank(r.get("voltage")),
                    "advertised_lat": position[0] if position else "", "advertised_lon": position[1] if position else "",
                    "heard_best_lat": best[0] if best else "", "heard_best_lon": best[1] if best else "",
                    "public_key": r.get("public_key", "")})
    return out


def packet_rows(paths):
    for path in paths:
        try:
            source = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with source:
            for line in source:
                try:
                    p = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(p, dict) or p.get("rec") != "packet":
                    continue
                yield {"time_utc": _iso(p.get("t")), "channel": p.get("ch", ""), "frequency_hz": p.get("freq", ""),
                       "network": p.get("network", ""), "node_id": p.get("node", ""), "name": p.get("name", ""),
                       "kind": p.get("kind", ""), "decode": p.get("dec", ""), "to": p.get("to", ""),
                       "hops": _blank(p.get("hops")), "rssi_dbm": _blank(p.get("rssi")),
                       "snr_db": _blank(p.get("snr")), "receiver_lat": _blank(p.get("lat")),
                       "receiver_lon": _blank(p.get("lon")), "node_lat": _blank(p.get("node_lat")),
                       "node_lon": _blank(p.get("node_lon")), "bytes": _blank(p.get("bytes"))}


def kml(nodes, title):
    marks = []
    for n in nodes:
        label = n["name"] or n["short_name"] or n["node_id"]
        about = "%s %s · %s · %s packets · best %s dBm" % (n["network"], n["node_id"], n["role"] or "node",
                                                           n["packets"], n["best_rssi_dbm"])
        for style, lat, lon, words in (("adv", n["advertised_lat"], n["advertised_lon"], "where it says it is"),
                                       ("rx", n["heard_best_lat"], n["heard_best_lon"], "heard best from here")):
            if lat == "" or lon == "":
                continue
            marks.append("<Placemark><name>%s</name><description>%s</description><styleUrl>#%s</styleUrl>"
                         "<Point><coordinates>%.7f,%.7f,0</coordinates></Point></Placemark>"
                         % (escape(label), escape("%s (%s)" % (about, words)), style, float(lon), float(lat)))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            "<name>%s</name>"
            '<Style id="adv"><IconStyle><color>ff4dc8ff</color></IconStyle></Style>'
            '<Style id="rx"><IconStyle><color>ff8c8c8c</color><scale>0.7</scale></IconStyle></Style>%s'
            "</Document></kml>\n" % (escape(title), "".join(marks)))


def export(rows, packet_logs, folder, stem=None):
    """Write the three files into folder/<stem>/ and return their paths."""
    stem = stem or time.strftime("quartermaster_lora_%Y%m%d-%H%M%S")
    out = Path(folder) / stem
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    nodes = node_rows(rows)
    written = []
    with open(out / "nodes.csv", "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=NODE_FIELDS)
        writer.writeheader()
        writer.writerows(nodes)
    written.append(out / "nodes.csv")
    with open(out / "packets.csv", "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=PACKET_FIELDS)
        writer.writeheader()
        writer.writerows(packet_rows(p for p in packet_logs if os.path.exists(p)))
    written.append(out / "packets.csv")
    (out / "nodes.kml").write_text(kml(nodes, "Quartermaster LoRa · %s" % stem), encoding="utf-8")
    written.append(out / "nodes.kml")
    return written
