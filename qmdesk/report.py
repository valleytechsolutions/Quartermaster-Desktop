"""A wardrive report as one HTML file: it opens in any browser, works offline, and can be shared or printed.

Charts are inline SVG and the map is a picture taken from the Analyze map, so nothing is fetched when it opens.
"""

import base64
import html
from pathlib import Path
import time

from PySide6.QtCore import QBuffer, QIODevice

from . import __version__, analysis, theme
from .analysis import BLE, BT, SECURITY_NOTES, WIFI
from .charts import category_color, security_color

FINDING_COLORS = {"bad": theme.RED, "warn": theme.AMBER, "ok": theme.GREEN, "info": theme.BLUE}


def esc(value):
    return html.escape(str(value if value is not None else ""))


def when(epoch, fmt="%Y-%m-%d %H:%M:%S"):
    return time.strftime(fmt, time.localtime(epoch)) if epoch else ""


def metres(m):
    return "%.1f km" % (m / 1000.0) if m >= 1000 else "%d m" % round(m)


def ring_svg(segments, center, sub, size=170):
    total = sum(v for _, v, _ in segments) or 1
    r, stroke = size / 2 - 14, 22
    circ = 2 * 3.14159265 * r
    out = ['<svg viewBox="0 0 %d %d" width="%d" height="%d">' % (size, size, size, size),
           '<circle cx="%g" cy="%g" r="%g" fill="none" stroke="%s" stroke-width="%d"/>' % (
               size / 2, size / 2, r, theme.LINE, stroke)]
    offset = 0.0
    for _, value, color in segments:
        length = circ * value / total
        out.append('<circle cx="%g" cy="%g" r="%g" fill="none" stroke="%s" stroke-width="%d" '
                   'stroke-dasharray="%.2f %.2f" stroke-dashoffset="%.2f" transform="rotate(-90 %g %g)"/>' % (
                       size / 2, size / 2, r, color, stroke, length, circ - length, -offset, size / 2, size / 2))
        offset += length
    out.append('<text x="50%%" y="48%%" text-anchor="middle" font-size="22" font-weight="700" fill="%s">%s</text>' %
               (theme.TEXT, esc(center)))
    out.append('<text x="50%%" y="60%%" text-anchor="middle" font-size="11" fill="%s">%s</text></svg>' %
               (theme.MUTED, esc(sub)))
    return "".join(out)


def bars_html(rows, empty="None"):
    if not rows:
        return '<p class="muted">%s</p>' % esc(empty)
    top = max(r[1] for r in rows) or 1
    out = ['<table class="bars">']
    for row in rows:
        name, value, color = row[:3]
        out.append('<tr><td class="bl">%s</td><td class="bt"><div style="width:%.1f%%;background:%s"></div></td>'
                   '<td class="bv">%s</td></tr>' % (esc(name), max(1.5, 100.0 * value / top), color,
                                                   "{:,}".format(value)))
    out.append("</table>")
    return "".join(out)


def legend(segments):
    total = sum(v for _, v, _ in segments) or 1
    return "".join('<div class="lg"><i style="background:%s"></i>%s<span>%s · %d%%</span></div>' % (
        c, esc(n), "{:,}".format(v), round(100.0 * v / total)) for n, v, c in segments)


def timeline_svg(bins, width=960, height=150):
    if not bins:
        return '<p class="muted">No times in this log</p>'
    top = max(b[1] + b[2] for b in bins) or 1
    n = len(bins)
    step = (width - 20) / n
    bw = max(1.0, step * 0.8)
    out = ['<svg viewBox="0 0 %d %d" width="100%%" preserveAspectRatio="none" style="height:%dpx">' % (
        width, height + 20, height + 20)]
    for i, (t, wifi, bt, alerts) in enumerate(bins):
        x = 10 + i * step
        hw, hb = height * wifi / top, height * bt / top
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (x, height - hw, bw, hw,
                                                                                    theme.WIFI_COLOR))
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (x, height - hw - hb, bw, hb,
                                                                                    theme.BLE_COLOR))
        if alerts:
            out.append('<circle cx="%.1f" cy="5" r="4" fill="%s"/>' % (x + bw / 2, theme.RED))
    for k in range(6):
        i = min(n - 1, round(k * (n - 1) / 5))
        out.append('<text x="%.1f" y="%d" font-size="11" fill="%s" text-anchor="middle">%s</text>' % (
            10 + i * step + bw / 2, height + 16, theme.FAINT, when(bins[i][0], "%H:%M")))
    out.append("</svg>")
    return "".join(out)


def route_svg(report, width=960, height=520):
    """The route and alerts drawn on a plain background, for when no map picture is at hand."""
    pts = report.bounds
    if not pts:
        return ""
    import math
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    k = math.cos(math.radians(sum(lats) / len(lats)))
    w = max(1e-6, (max(lons) - min(lons)) * k)
    h = max(1e-6, max(lats) - min(lats))
    scale = min((width - 40) / w, (height - 40) / h)

    def xy(lat, lon):
        return 20 + (lon - min(lons)) * k * scale, height - 20 - (lat - min(lats)) * scale

    out = ['<svg viewBox="0 0 %d %d" width="100%%" style="background:#0e1118;border-radius:10px">' % (width, height)]
    for piece in report.route:
        d = " ".join("%.1f,%.1f" % xy(lat, lon) for lat, lon, _ in piece)
        out.append('<polyline points="%s" fill="none" stroke="#000" stroke-opacity=".6" stroke-width="7" '
                   'stroke-linejoin="round"/>' % d)
        out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="3.5" stroke-linejoin="round"/>' % (
            d, theme.GOLD))
    for a in report.alerts:
        if a["lat"] is not None:
            x, y = xy(a["lat"], a["lon"])
            out.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s" stroke="#000" stroke-width="1.5"/>' % (
                x, y, 6 if a["alert"] else 4, category_color(a["category"])))
    out.append("</svg>")
    return "".join(out)


def picture_html(image):
    if image is None or image.isNull():
        return ""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = base64.b64encode(bytes(buffer.data())).decode("ascii")
    return '<img class="map" alt="Map of the drive" src="data:image/png;base64,%s">' % data


def table(head, rows):
    out = ['<table class="t"><tr>%s</tr>' % "".join("<th>%s</th>" % esc(h) for h in head)]
    for row in rows:
        out.append("<tr>%s</tr>" % "".join(
            '<td style="color:%s">%s</td>' % (c[1], esc(c[0])) if isinstance(c, tuple) else "<td>%s</td>" % esc(c)
            for c in row))
    out.append("</table>")
    return "".join(out)


def build(report, picture=None):
    r = report
    wifi, bt = r.wifi, r.bluetooth
    alerts = [a for a in r.alerts if a["alert"]]
    sec = r.security()
    sec_segments = [(n, v, security_color(n)) for n, v in sec]
    speed = r.distance_m / r.moving_s * 3.6 if r.moving_s else 0
    title = "Wardrive report, %s" % when(r.started, "%A %d %B %Y") if r.started else "Wardrive report"
    stats = [("Wi-Fi networks", "{:,}".format(len(wifi)), theme.WIFI_COLOR),
             ("Bluetooth", "{:,}".format(len(bt)), theme.BLE_COLOR),
             ("Alerts", "{:,}".format(len(alerts)), theme.RED),
             ("Detections", "{:,}".format(len(r.alerts)), theme.AMBER),
             ("Driven", metres(r.distance_m), theme.TEXT),
             ("Drive time", "%d:%02d" % (r.duration // 3600, r.duration % 3600 // 60), theme.TEXT)]
    parts = ["""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title><style>
body{background:%(BG)s;color:%(TEXT)s;font:14px/1.45 Inter,"Noto Sans","DejaVu Sans",sans-serif;margin:0;padding:24px}
main{max-width:1100px;margin:0 auto} h1{font-size:24px;margin:0 0 4px} h2{color:%(GOLD)s;font-size:13px;
letter-spacing:1px;text-transform:uppercase;margin:0 0 10px} .muted{color:%(MUTED)s}
.card{background:%(PANEL)s;border:1px solid %(LINE)s;border-radius:12px;padding:16px;margin:12px 0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:16px 0}
.stat{background:%(PANEL)s;border:1px solid %(LINE)s;border-radius:12px;padding:10px 14px}
.stat b{display:block;font-size:24px} .stat span{color:%(MUTED)s;font-size:11px;letter-spacing:1px;
text-transform:uppercase} .two{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}
.two .card{margin:0} .bars{width:100%%;border-collapse:collapse} .bars td{padding:3px 4px}
.bl{width:42%%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:260px}
.bt div{height:9px;border-radius:5px} .bt{background:%(LINE)s;border-radius:5px} .bv{width:60px;text-align:right;
color:%(MUTED)s} .ring{display:flex;gap:16px;align-items:center;flex-wrap:wrap} .lg{display:flex;gap:8px;
align-items:center;margin:3px 0} .lg i{width:10px;height:10px;border-radius:3px;display:inline-block}
.lg span{color:%(MUTED)s;margin-left:auto;padding-left:16px} .t{width:100%%;border-collapse:collapse;font-size:12.5px}
.t th{text-align:left;color:%(MUTED)s;border-bottom:1px solid %(LINE)s;padding:6px} .t td{padding:5px 6px;
border-bottom:1px solid #161a23;vertical-align:top} img.map{width:100%%;border-radius:10px;display:block}
li{margin:4px 0} footer{color:%(FAINT)s;font-size:12px;margin-top:24px}
@media print{body{background:#fff;color:#000}.card,.stat{background:#fff;border-color:#ccc}}
</style></head><body><main>""" % dict(theme.__dict__, title=esc(title))]
    parts.append("<h1>%s</h1><div class='muted'>%s – %s · %s · %s</div>" % (
        esc(title), when(r.started, "%H:%M"), when(r.ended, "%H:%M"), "{:,} rows".format(r.rows),
        esc(", ".join(p.name for p in r.files[:4]) + (" and %d more" % (len(r.files) - 4) if len(r.files) > 4
                                                       else ""))))
    parts.append('<div class="stats">%s</div>' % "".join(
        '<div class="stat"><span>%s</span><b style="color:%s">%s</b></div>' % (esc(n), c, esc(v)) for n, v, c in stats))
    parts.append('<div class="card"><h2>What this drive found</h2><ul>%s</ul></div>' % "".join(
        '<li><b style="color:%s">%s</b> %s</li>' % (FINDING_COLORS[lv], {"bad": "▲", "warn": "●", "ok": "✓",
                                                                        "info": "•"}[lv], esc(t))
        for lv, t, _ in r.findings()))
    parts.append('<div class="card"><h2>Route</h2>%s<p class="muted">%s driven · average %.0f km/h · gold pins are '
                 'alerts, smaller dots detections</p></div>' % (picture_html(picture) or route_svg(r),
                                                               metres(r.distance_m), speed))
    parts.append('<div class="two"><div class="card"><h2>Security</h2><div class="ring">%s<div>%s</div></div>'
                 '<p class="muted">%s</p></div>' % (ring_svg(sec_segments, "{:,}".format(len(wifi)), "networks"),
                                                    legend(sec_segments),
                                                    "<br>".join("<b>%s</b>: %s" % (esc(n), esc(SECURITY_NOTES[n]))
                                                                for n, _ in sec)))
    band_rows = [("%s GHz" % b, n, theme.BAND_COLORS.get(b, theme.MUTED)) for b, n in r.bands() if b != "?"]
    band_rows += [("Bluetooth LE", len(r.of(BLE)), theme.BLE_COLOR), ("Bluetooth classic", len(r.of(BT)),
                                                                       theme.BT_COLOR)]
    parts.append('<div class="card"><h2>Bands</h2>%s<h2 style="margin-top:14px">What the names say</h2>%s</div>'
                 '</div>' % (bars_html([b for b in band_rows if b[1]]),
                             bars_html([(k, n, theme.BLUE) for k, n in r.name_kinds()])))
    parts.append('<div class="card"><h2>New devices over the drive</h2>%s</div>' % timeline_svg(r.timeline))
    parts.append('<div class="two"><div class="card"><h2>Most common network names</h2>%s</div>'
                 '<div class="card"><h2>Most seen devices</h2>%s</div></div>' % (
                     bars_html([(n["name"], n["aps"], security_color(n["security"])) for n in r.top_names(12)]),
                     bars_html([(d.name or d.mac, d.count, theme.device_color(d.kind, d.band))
                                for d in r.most_seen(limit=12)])))
    parts.append('<div class="two"><div class="card"><h2>Wi-Fi makers</h2>%s</div><div class="card"><h2>Bluetooth '
                 'makers</h2>%s</div></div>' % (
                     bars_html([(v, n, theme.WIFI_COLOR) for v, n in r.vendors((WIFI,), 12)], "No vendor list"),
                     bars_html([(v, n, theme.BLE_COLOR) for v, n in r.vendors((BLE, BT), 12)], "No vendor list")))
    rows = []
    for a in r.alerts[:400]:
        rows.append([(when(a["first"], "%H:%M:%S"), theme.RED if a["alert"] else theme.MUTED),
                     (a["label"] + (" (following)" if a["following"] else ""), category_color(a["category"])),
                     a["name"] or "—", a["address"], a["confidence"], "%d×" % a["count"],
                     "%.5f, %.5f" % (a["lat"], a["lon"]) if a["lat"] is not None else "—", a["evidence"]])
    parts.append('<div class="card"><h2>Alerts and detections</h2>%s</div>' % (
        table(("Time", "Kind", "Name", "Address", "Confidence", "Seen", "Where", "Evidence"), rows) if rows
        else '<p class="muted">Nothing flagged on this drive.</p>'))
    travel = r.travelled(20)
    if travel:
        parts.append('<div class="card"><h2>Travelled with you</h2>%s</div>' % table(
            ("Name", "Address", "Type", "Heard over", "For", "Vendor"),
            [[d.name or "—", d.mac, analysis.KIND_NAMES.get(d.kind, d.kind), metres(d.spread),
              "%d min" % (d.seconds // 60), d.vendor] for d in travel]))
    risky = r.risky()[:200]
    if risky:
        parts.append('<div class="card"><h2>Networks worth a look</h2>%s</div>' % table(
            ("Name", "Address", "Security", "Why", "Best", "Vendor"),
            [[d.name or "(hidden)", d.mac, (d.security, security_color(d.security)), (why, theme.AMBER),
              "%s dBm" % d.best if d.best is not None else "", d.vendor] for d, why in risky]))
    parts.append("<footer>Made by Quartermaster Desktop %s on %s. Listen-only: everything here was heard, nothing "
                 "was joined or sent to.</footer></main></body></html>" % (esc(__version__),
                                                                         when(time.time(), "%Y-%m-%d %H:%M")))
    return "".join(parts)


def write_report(report, folder, picture=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(report.started or time.time()))
    path = folder / ("wardrive-report_%s.html" % stamp)
    tmp = path.with_suffix(".part")
    tmp.write_text(build(report, picture), encoding="utf-8")
    tmp.replace(path)
    return path
