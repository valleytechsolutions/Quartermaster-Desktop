"""Exports of a drive for other mapping tools, as Kismet's log tools make them (ideas only, none of their code):

- KML for Google Earth and most GIS tools: the route, every network and device in folders by kind and security,
  and every alert, each with its details.
- GPX for GPS tools and route planners: the route as a track, and the alerts as waypoints.
- GeoJSON for web maps, QGIS and scripts: the route, every device and every alert as features.

Built from the same Report as Analyze, so a device is placed where Analyze places it. No Qt in here.
"""

import json
from pathlib import Path
import re
import time
from xml.sax.saxutils import escape, quoteattr

from . import __version__
from .analysis import BLE, BT, WIFI, analyze

FORMATS = {"kml": ("KML (Google Earth)", ".kml"), "gpx": ("GPX (GPS track)", ".gpx"),
           "geojson": ("GeoJSON (web maps, QGIS)", ".geojson")}
APP = "Quartermaster Desktop %s" % __version__
# KML colours are aabbggrr.
SECURITY_STYLE = {"Open": "ff3b3bef", "WEP": "ff3b3bef", "WPA": "ff2b9cf5", "WPA2": "ff5ec522",
                  "WPA2/WPA3": "ffd9a514", "WPA3": "ffd9a514", "OWE": "ffd9a514", "Enterprise": "fff07a8b"}
BLUETOOTH_STYLE = "fff6823b"
ALERT_STYLE = "ff0000ff"
_XML_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")


def clean(text):
    """Text that is safe in XML: no control characters, which a malformed network name may carry."""
    return _XML_BAD.sub(lambda m: "\\x%02x" % ord(m.group(0)) if ord(m.group(0)) < 256 else "",
                        "" if text is None else str(text))


def _x(text):
    return escape(clean(text))


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch)) if isinstance(epoch, (int, float)) else None


def _coord(value):
    return ("%.7f" % value).rstrip("0").rstrip(".")


def _device_props(d):
    row = d.row()
    return {"kind": row["type"], "mac": row["mac"].upper(), "name": row["name"], "security": row["security"],
            "auth": row["auth"], "channel": row["channel"], "band": row["band"], "vendor": row["vendor"],
            "random_address": row["random"], "best_rssi": row["best"], "sightings": row["count"],
            "first_seen": iso(row["first"]), "last_seen": iso(row["last"]), "wps": row["wps"],
            "detection": (row["detection"] or {}).get("label") if row["detection"] else None}


def _alert_props(a):
    return {"kind": a.get("label") or a.get("category"), "category": a.get("category"), "name": a.get("name"),
            "address": a.get("address"), "confidence": a.get("confidence"), "evidence": a.get("evidence"),
            "vendor": a.get("vendor"), "alerted": bool(a.get("alert")), "following": bool(a.get("following")),
            "first_seen": iso(a.get("first")), "last_seen": iso(a.get("last")), "count": a.get("count")}


def _placed(devices):
    for d in devices:
        where = d.where
        if where and where[0] is not None and where[1] is not None:
            yield d, where


def _describe(props):
    lines = []
    for key, value in props.items():
        if value is None or value == "" or value is False and key != "alerted":
            continue
        if isinstance(value, bool):
            value = "yes" if value else "no"
        lines.append("<b>%s</b>: %s" % (escape(key.replace("_", " ").capitalize()), _x(value)))
    return "<br/>".join(lines)


def kml(report, title="Wardrive"):
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2">', "<Document>",
           "<name>%s</name>" % _x(title), "<description>%s</description>" % _x("Exported by " + APP)]
    styles = dict(("sec-" + re.sub(r"\W", "", k).lower(), v) for k, v in SECURITY_STYLE.items())
    styles.update({"sec-unknown": "ff9e9e9e", "bluetooth": BLUETOOTH_STYLE, "alert": ALERT_STYLE})
    for name, color in styles.items():
        out.append('<Style id="%s"><IconStyle><color>%s</color><scale>%s</scale><Icon><href>'
                   'http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>'
                   '<LabelStyle><scale>0</scale></LabelStyle></Style>' % (name, color, "1.1" if name == "alert"
                                                                            else "0.7"))
    out.append('<Style id="route"><LineStyle><color>ff00d7ff</color><width>4</width></LineStyle></Style>')
    if report.route:
        out.append("<Folder><name>Route</name>")
        for i, piece in enumerate(report.route):
            if len(piece) < 2:
                continue
            coords = " ".join("%s,%s" % (_coord(p[1]), _coord(p[0])) for p in piece)
            out.append("<Placemark><name>Route %d</name><styleUrl>#route</styleUrl>%s<LineString><tessellate>1"
                       "</tessellate><coordinates>%s</coordinates></LineString></Placemark>" % (
                           i + 1, "<TimeSpan><begin>%s</begin><end>%s</end></TimeSpan>" % (iso(piece[0][2]),
                                                                                         iso(piece[-1][2]))
                           if piece[0][2] and piece[-1][2] else "", coords))
        out.append("</Folder>")
    wifi = sorted(_placed(report.wifi), key=lambda dw: (dw[0].security or "~", dw[0].name, dw[0].mac))
    if wifi:
        out.append("<Folder><name>Wi-Fi networks (%d)</name>" % len(wifi))
        current = None
        for d, where in wifi:
            security = d.security or "Unknown"
            if security != current:
                if current is not None:
                    out.append("</Folder>")
                count = sum(1 for e, _ in wifi if (e.security or "Unknown") == security)
                out.append("<Folder><name>%s (%d)</name>" % (_x(security), count))
                current = security
            style = "sec-" + re.sub(r"\W", "", security).lower()
            out.append(_placemark(d.name or "(hidden)", style if style[4:] in
                                  [re.sub(r"\W", "", k).lower() for k in SECURITY_STYLE] else "sec-unknown",
                                  _device_props(d), where, d.first))
        out.append("</Folder></Folder>")
    bt = list(_placed(report.bluetooth))
    if bt:
        out.append("<Folder><name>Bluetooth (%d)</name>" % len(bt))
        for d, where in bt:
            out.append(_placemark(d.name or d.mac.upper(), "bluetooth", _device_props(d), where, d.first))
        out.append("</Folder>")
    alerts = [a for a in report.alerts if a.get("lat") is not None and a.get("lon") is not None]
    if alerts:
        out.append("<Folder><name>Alerts (%d)</name>" % len(alerts))
        for a in alerts:
            name = "%s: %s" % (a.get("label") or a.get("category"), a.get("name") or a.get("address") or "")
            out.append(_placemark(name, "alert", _alert_props(a), (a["lat"], a["lon"]), a.get("first")))
        out.append("</Folder>")
    out += ["</Document>", "</kml>"]
    return "\n".join(out) + "\n"


def _placemark(name, style, props, where, when):
    stamp = "<TimeStamp><when>%s</when></TimeStamp>" % iso(when) if iso(when) else ""
    return ("<Placemark><name>%s</name><description><![CDATA[%s]]></description><styleUrl>#%s</styleUrl>%s"
            "<Point><coordinates>%s,%s</coordinates></Point></Placemark>" % (
                _x(name), _describe(props).replace("]]>", "]]&gt;"), style, stamp, _coord(where[1]),
                _coord(where[0])))


def gpx(report, title="Wardrive"):
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator=%s xmlns="http://www.topografix.com/GPX/1/1">' % quoteattr(APP),
           "<metadata><name>%s</name>%s</metadata>" % (_x(title), "<time>%s</time>" % iso(report.started)
                                                       if report.started else "")]
    for a in report.alerts:
        if a.get("lat") is None or a.get("lon") is None:
            continue
        out.append('<wpt lat="%s" lon="%s">%s<name>%s</name><desc>%s</desc><type>%s</type></wpt>' % (
            _coord(a["lat"]), _coord(a["lon"]), "<time>%s</time>" % iso(a.get("first")) if iso(a.get("first"))
            else "", _x("%s: %s" % (a.get("label") or a.get("category"), a.get("name") or a.get("address") or "")),
            _x(a.get("evidence") or ""), _x(a.get("category") or "")))
    if report.route:
        out.append("<trk><name>%s</name>" % _x(title))
        for piece in report.route:
            out.append("<trkseg>")
            for lat, lon, when in piece:
                out.append('<trkpt lat="%s" lon="%s">%s</trkpt>' % (
                    _coord(lat), _coord(lon), "<time>%s</time>" % iso(when) if iso(when) else ""))
            out.append("</trkseg>")
        out.append("</trk>")
    out.append("</gpx>")
    return "\n".join(out) + "\n"


def geojson(report, title="Wardrive"):
    features = []
    pieces = [[[p[1], p[0]] for p in piece] for piece in report.route if len(piece) >= 2]
    if pieces:
        features.append({"type": "Feature", "geometry": {"type": "MultiLineString", "coordinates": pieces},
                         "properties": {"layer": "route", "name": title, "start": iso(report.started),
                                        "end": iso(report.ended), "distance_m": round(report.distance_m, 1)}})
    for d, where in _placed(list(report.wifi) + list(report.bluetooth)):
        props = dict(_device_props(d), layer="wifi" if d.kind == WIFI else "bluetooth")
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [where[1], where[0]]},
                         "properties": props})
    for a in report.alerts:
        if a.get("lat") is None or a.get("lon") is None:
            continue
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [a["lon"], a["lat"]]},
                         "properties": dict(_alert_props(a), layer="alert")})
    return json.dumps({"type": "FeatureCollection", "name": title, "generator": APP, "features": features},
                      ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")) + "\n"


WRITERS = {"kml": kml, "gpx": gpx, "geojson": geojson}


def title_of(paths):
    names = [Path(p).name for p in paths]
    return names[0] if len(names) == 1 else "%s and %d more" % (names[0], len(names) - 1)


def export(paths, fmt, out_path, root=None, report=None):
    """Write the logs at paths, as one drive, to out_path in fmt. Returns what was written, in counts."""
    if fmt not in WRITERS:
        raise ValueError("unknown export format %r: use one of %s" % (fmt, ", ".join(WRITERS)))
    if report is None:
        report = analyze([Path(p) for p in paths], root=root, classify=True)
    text = WRITERS[fmt](report, title_of(paths))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp = out_path.with_name(out_path.name + ".part")
    temp.write_text(text, encoding="utf-8")
    temp.replace(out_path)
    return {"path": out_path, "wifi": len(report.wifi), "bluetooth": len(report.of(BLE, BT)),
            "alerts": len(report.alerts), "route": sum(len(p) for p in report.route), "bytes": len(text.encode())}


def with_suffix(path, fmt):
    """The file name with the format's suffix, in place of another export suffix: drive.kml as GPX is drive.gpx."""
    text = str(path)
    for _, suffix in FORMATS.values():
        if text.lower().endswith(suffix):
            text = text[:-len(suffix)]
            break
    return text + FORMATS[fmt][1]


def default_name(paths, fmt):
    stem = Path(paths[0]).name
    for suffix in (".gz", ".csv", ".wiglecsv"):
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
    return stem + FORMATS[fmt][1]
