"""A wardrive report as one HTML file: it opens in any browser, works offline, and can be shared or printed.

Laid out like a professional survey report: a cover with the security grade, an executive summary, the route,
activity, security, spectrum, networks, vendors, detections, a searchable and sortable inventory of every device,
and how it was all worked out. Charts are inline SVG, the map is a picture taken from the Analyze map and the logo
is embedded, so nothing is fetched when it opens. It follows the system's light or dark mode, has a switch for it,
and prints cleanly to paper or PDF.
"""

import base64
import html
import math
from pathlib import Path
import time

from PySide6.QtCore import QBuffer, QIODevice

from . import __version__, analysis, theme
from .analysis import BLE, BT, SECURITY_NOTES, SECURITY_ORDER, SECURITY_SCORE, WIFI
from .charts import category_color, heat_color, security_color
from .oui import RANDOM, UNKNOWN

FINDING_COLORS = theme.Tokens({"bad": "RED", "warn": "AMBER", "ok": "GREEN", "info": "BLUE"})
FINDING_NAMES = {"bad": "High", "warn": "Medium", "ok": "Good", "info": "Info"}
INVENTORY_LIMIT = 5000
ASSETS = Path(__file__).resolve().parent / "assets"


def esc(value):
    return html.escape(str(value if value is not None else ""))


def when(epoch, fmt="%Y-%m-%d %H:%M:%S"):
    return time.strftime(fmt, time.localtime(epoch)) if epoch else ""


def metres(m):
    return "%.1f km" % (m / 1000.0) if m >= 1000 else "%d m" % round(m)


def num(value):
    return "{:,}".format(value)


def pct(part, whole):
    return "%d%%" % round(100.0 * part / whole) if whole else "0%"


def kmh(value):
    return "%.0f km/h" % value if value >= 0.5 else "—"


def logo_uri():
    try:
        return "data:image/png;base64," + base64.b64encode((ASSETS / "icon.png").read_bytes()).decode("ascii")
    except OSError:
        return ""


# Charts
def ring_svg(segments, center, sub, size=180):
    total = sum(v for _, v, _ in segments) or 1
    r, stroke = size / 2 - 16, 20
    circ = 2 * math.pi * r
    c = size / 2
    out = ['<svg class="ring" viewBox="0 0 %d %d" width="%d" height="%d" role="img">' % (size, size, size, size),
           '<circle cx="%g" cy="%g" r="%g" fill="none" class="track" stroke-width="%d"/>' % (c, c, r, stroke)]
    offset = 0.0
    for name, value, color in segments:
        length = circ * value / total
        out.append('<circle cx="%g" cy="%g" r="%g" fill="none" stroke="%s" stroke-width="%d" '
                   'stroke-dasharray="%.2f %.2f" stroke-dashoffset="%.2f" transform="rotate(-90 %g %g)">'
                   '<title>%s: %s (%s)</title></circle>' % (c, c, r, color, stroke, max(0.0, length - 1.2),
                                                           circ - length + 1.2, -offset, c, c, esc(name), num(value),
                                                           pct(value, total)))
        offset += length
    out.append('<text x="50%%" y="49%%" text-anchor="middle" class="big">%s</text>' % esc(center))
    out.append('<text x="50%%" y="61%%" text-anchor="middle" class="small">%s</text></svg>' % esc(sub))
    return "".join(out)


def grade_svg(grade, size=150):
    c, r, stroke = size / 2, size / 2 - 12, 11
    circ = 2 * math.pi * r
    if not grade:
        return ""
    length = circ * max(1, grade["score"]) / 100.0
    return ('<svg class="grade" viewBox="0 0 {s} {s}" width="{s}" height="{s}" role="img" aria-label="Grade {l}">'
            '<circle cx="{c}" cy="{c}" r="{r}" fill="none" class="track" stroke-width="{w}"/>'
            '<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{col}" stroke-width="{w}" stroke-linecap="round" '
            'stroke-dasharray="{a:.2f} {b:.2f}" transform="rotate(-90 {c} {c})"/>'
            '<text x="50%" y="52%" text-anchor="middle" font-size="58" font-weight="800" fill="{col}">{l}</text>'
            '<text x="50%" y="72%" text-anchor="middle" class="small">{sc} / 100</text></svg>').format(
        s=size, c=c, r=r, w=stroke, col=grade["color"], a=length, b=circ - length, l=esc(grade["letter"]),
        sc=grade["score"])


def bars_html(rows, empty="None"):
    """rows: [(label, value, colour, shown value?)]"""
    if not rows:
        return '<p class="muted">%s</p>' % esc(empty)
    top = max(r[1] for r in rows) or 1
    out = ['<table class="bars">']
    for row in rows:
        name, value, color = row[:3]
        shown = row[3] if len(row) > 3 else num(value)
        out.append('<tr><td class="bl" title="%s">%s</td><td class="bt"><div style="width:%.1f%%;background:%s">'
                   '</div></td><td class="bv">%s</td></tr>' % (esc(name), esc(name), max(1.5, 100.0 * value / top),
                                                               color, esc(shown)))
    out.append("</table>")
    return "".join(out)


def legend(segments):
    total = sum(v for _, v, _ in segments) or 1
    return "".join('<div class="lg"><i style="background:%s"></i>%s<span>%s · %s</span></div>' % (
        c, esc(n), num(v), pct(v, total)) for n, v, c in segments)


def key(items):
    return '<div class="key">%s</div>' % "".join('<span><i style="background:%s"></i>%s</span>' % (c, esc(n))
                                                 for n, c in items)


def _ticks(top, n=4):
    return [top * k / n for k in range(1, n + 1)]


def timeline_svg(bins, width=1000, height=170):
    if not bins:
        return '<p class="muted">No times in this log</p>'
    top = max(b[1] + b[2] for b in bins) or 1
    left, bottom = 46, height - 22
    plot_w, plot_h = width - left - 10, bottom - 14
    n = len(bins)
    step = plot_w / n
    bw = max(1.0, step * 0.78)
    out = ['<svg class="chart" viewBox="0 0 %d %d" preserveAspectRatio="none" role="img">' % (width, height)]
    for v in _ticks(top):
        y = bottom - plot_h * v / top
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" '
                   'text-anchor="end">%s</text>' % (left, width - 10, y, y, left - 6, y + 4, num(int(round(v)))))
    fmt = "%H:%M:%S" if (bins[-1][0] - bins[0][0]) < 600 else "%H:%M"
    for i, (t, wifi, bt, alerts) in enumerate(bins):
        x = left + i * step
        hw, hb = plot_h * wifi / top, plot_h * bt / top
        tip = "%s: %d new Wi-Fi, %d new Bluetooth%s" % (when(t, fmt), wifi, bt,
                                                        ", %d alerts" % alerts if alerts else "")
        out.append('<g><title>%s</title><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" rx="1.5"/>'
                   '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" rx="1.5"/></g>' % (
                       esc(tip), x, bottom - hw, bw, hw, theme.WIFI_COLOR, x, bottom - hw - hb, bw, hb,
                       theme.BLE_COLOR))
        if alerts:
            out.append('<circle cx="%.1f" cy="8" r="4" fill="%s"/>' % (x + bw / 2, theme.RED))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" class="base"/>' % (left, width - 10, bottom, bottom))
    labels = min(n, 7)
    for k in range(labels):
        i = min(n - 1, round(k * (n - 1) / max(1, labels - 1)))
        out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (
            left + i * step + bw / 2, height - 6, when(bins[i][0], fmt)))
    out.append("</svg>")
    return "".join(out)


def curve_svg(points, width=1000, height=200):
    if len(points) < 2:
        return '<p class="muted">Not enough times in this log</p>'
    t0, t1 = points[0][0], points[-1][0]
    span = max(1e-6, t1 - t0)
    top = max(1, max(w + b for _, w, b in points))
    left, bottom = 50, height - 22
    plot_w, plot_h = width - left - 12, bottom - 10

    def xy(t, v):
        return left + plot_w * (t - t0) / span, bottom - plot_h * v / top

    out = ['<svg class="chart" viewBox="0 0 %d %d" preserveAspectRatio="none" role="img"><defs>' % (width, height)]
    for name, color in (("gw", theme.WIFI_COLOR), ("gb", theme.BLE_COLOR)):
        out.append('<linearGradient id="%s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="%s" '
                   'stop-opacity=".45"/><stop offset="1" stop-color="%s" stop-opacity=".04"/></linearGradient>' % (
                       name, color, color))
    out.append("</defs>")
    for v in _ticks(top):
        y = bottom - plot_h * v / top
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" '
                   'text-anchor="end">%s</text>' % (left, width - 12, y, y, left - 6, y + 4, num(int(round(v)))))
    for values, color, grad in (([w + b for _, w, b in points], theme.BLE_COLOR, "gb"),
                                ([w for _, w, _ in points], theme.WIFI_COLOR, "gw")):
        line = " ".join("%.1f,%.1f" % xy(p[0], v) for p, v in zip(points, values))
        out.append('<polygon points="%.1f,%d %s %.1f,%d" fill="url(#%s)"/>' % (left, bottom, line, left + plot_w,
                                                                             bottom, grad))
        out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="2.2" stroke-linejoin="round"/>' % (
            line, color))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" class="base"/>' % (left, width - 12, bottom, bottom))
    fmt = "%H:%M:%S" if span < 600 else ("%H:%M" if span < 86400 * 0.9 else "%d %b %H:%M")
    for k in range(6):
        t = t0 + span * k / 5
        anchor = "start" if k == 0 else "end" if k == 5 else "middle"
        out.append('<text x="%.1f" y="%d" class="axis" text-anchor="%s">%s</text>' % (
            xy(t, 0)[0], height - 6, anchor, when(t, fmt)))
    w, b = points[-1][1], points[-1][2]
    out.append('<text x="%.1f" y="%.1f" class="axis strong" text-anchor="end">%s total</text>' % (
        left + plot_w - 4, xy(t1, w + b)[1] - 8 if w + b < top * 0.9 else 24, num(w + b)))
    out.append("</svg>")
    return "".join(out)


def columns_svg(columns, color, title, width=480, height=170):
    if not columns:
        return '<div class="cols"><div class="ct">%s</div><p class="muted">None found</p></div>' % esc(title)
    top = max(v for _, v in columns) or 1
    left, bottom = 30, height - 20
    plot_w, plot_h = width - left - 6, bottom - 10
    n = len(columns)
    step = plot_w / n
    bw = max(3.0, min(28.0, step * 0.72))
    out = ['<div class="cols"><div class="ct">%s</div><svg class="chart" viewBox="0 0 %d %d" role="img">' % (
        esc(title), width, height)]
    for v in _ticks(top, 2):
        y = bottom - plot_h * v / top
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" '
                   'text-anchor="end">%s</text>' % (left, width - 6, y, y, left - 4, y + 4, num(int(round(v)))))
    every = max(1, int(math.ceil(n / max(1, plot_w / 26))))
    for i, (ch, v) in enumerate(columns):
        x = left + i * step + (step - bw) / 2
        h = max(2.0, plot_h * v / top)
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s"><title>Channel %s: %s '
                   'networks</title></rect>' % (x, bottom - h, bw, h, color, esc(ch), num(v)))
        if i % every == 0:
            out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (x + bw / 2, height - 5,
                                                                                         esc(ch)))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" class="base"/></svg></div>' % (left, width - 6, bottom,
                                                                                    bottom))
    return "".join(out)


def route_svg(report, width=1000, height=560):
    """The route and alerts drawn on a plain background, for when no map picture is at hand."""
    pts = report.bounds
    if not pts:
        return ""
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    k = math.cos(math.radians(sum(lats) / len(lats)))
    w = max(1e-6, (max(lons) - min(lons)) * k)
    h = max(1e-6, max(lats) - min(lats))
    scale = min((width - 40) / w, (height - 40) / h)

    def xy(lat, lon):
        return 20 + (lon - min(lons)) * k * scale, height - 20 - (lat - min(lats)) * scale

    out = ['<svg class="map" viewBox="0 0 %d %d" style="background:#0e1118">' % (width, height)]
    heat = iter(report.route_heat)
    for piece in report.route:
        screen = [xy(lat, lon) for lat, lon, _ in piece]
        d = " ".join("%.1f,%.1f" % pt for pt in screen)
        out.append('<polyline points="%s" fill="none" stroke="#000" stroke-opacity=".6" stroke-width="8" '
                   'stroke-linejoin="round" stroke-linecap="round"/>' % d)
        for a, b in zip(screen, screen[1:]):
            v = next(heat, (0, 0, 0.0))[2]
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="4" '
                       'stroke-linecap="round"/>' % (a[0], a[1], b[0], b[1], heat_color(v)))
        next(heat, None)
    for a in report.alerts:
        if a["lat"] is not None:
            x, y = xy(a["lat"], a["lon"])
            out.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s" stroke="#000" stroke-width="1.5"><title>%s'
                       '</title></circle>' % (x, y, 7 if a["alert"] else 5, category_color(a["category"]),
                                              esc(a["label"])))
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


# Tables
def cell(c, right=False):
    """A table cell: text, (text, colour), or (text, colour, sort value). right: a number, lined up on the right."""
    cls = ' class="n"' if right else ""
    if isinstance(c, tuple):
        text, color = c[0], c[1]
        sort = ' data-v="%s"' % esc(c[2]) if len(c) > 2 else ""
        style = ' style="color:%s"' % color if color else ""
        return "<td%s%s%s>%s</td>" % (cls, style, sort, esc(text))
    return "<td%s>%s</td>" % (cls, esc(c))


def table(head, rows, cls="", numeric=()):
    out = ['<div class="tw"><table class="t sortable %s"><thead><tr>%s</tr></thead><tbody>' % (cls, "".join(
        '<th%s>%s</th>' % (' class="n"' if i in numeric else "", esc(h)) for i, h in enumerate(head)))]
    for row in rows:
        out.append("<tr>%s</tr>" % "".join(cell(c, i in numeric) for i, c in enumerate(row)))
    out.append("</tbody></table></div>")
    return "".join(out)


def pill(text, color):
    return '<span class="pill" style="color:%s;border-color:%s">%s</span>' % (color, color, esc(text))


# The page
def section(anchor, number, title, lead, body):
    return ('<section id="%s"><header class="sh"><span class="num">%02d</span><div><h2>%s</h2>'
            '<p class="lead">%s</p></div></header>%s</section>' % (anchor, number, esc(title), esc(lead), body))


def card(title, body, hint="", cls=""):
    head = '<div class="ch"><h3>%s</h3>%s</div>' % (esc(title), '<span class="hint">%s</span>' % esc(hint)
                                                     if hint else "") if title or hint else ""
    return '<div class="card %s">%s%s</div>' % (cls, head, body)


NAV = (("summary", "Summary"), ("route", "Route"), ("activity", "Activity"), ("security", "Security"),
       ("spectrum", "Spectrum"), ("networks", "Networks"), ("vendors", "Vendors"), ("detections", "Detections"),
       ("inventory", "Inventory"), ("method", "Method"))


def build(report, picture=None):
    r = report
    sm = r.summary()
    grade = r.grade()
    wifi = r.wifi
    sec = r.security()
    sec_segments = [(n, v, security_color(n)) for n, v in sec]
    day = when(r.started, "%A %d %B %Y") if r.started else "Undated drive"
    title = "Wardrive report, %s" % day
    files = ", ".join(p.name for p in r.files[:3]) + (" and %d more" % (len(r.files) - 3) if len(r.files) > 3 else "")
    report_id = "QM-%s" % when(r.started or time.time(), "%Y%m%d-%H%M")
    parts = [HEAD % dict(theme.__dict__, title=esc(title))]

    # Cover
    meta = []
    if r.meta.get("appRelease"):
        meta.append(("Logged by", r.meta["appRelease"]))
    if r.meta.get("model"):
        meta.append(("Device", r.meta["model"]))
    meta += [("Window", "%s – %s" % (when(r.started, "%H:%M"), when(r.ended, "%H:%M")) if r.started else "—"),
             ("Logs", files or "—"), ("Rows", num(r.rows)), ("Report", report_id)]
    logo = logo_uri()
    parts.append('<header class="cover"><div class="brand">%s<div><b>QUARTERMASTER</b><span>Desktop · Wardrive '
                 'intelligence</span></div></div><button class="theme" type="button" onclick="qmTheme()" '
                 'aria-label="Switch light or dark">◐</button>' % (
                     '<img src="%s" alt="">' % logo if logo else ""))
    parts.append('<div class="hero"><div class="ht"><div class="kicker">Wardrive survey report</div><h1>%s</h1>'
                 '<p class="sub">%s driven in %s · %s devices heard · listen-only</p><dl class="meta">%s</dl></div>'
                 % (esc(day), metres(r.distance_m), esc(analysis.clock(r.duration)), num(sm["devices"]),
                    "".join("<div><dt>%s</dt><dd>%s</dd></div>" % (esc(k), esc(v)) for k, v in meta)))
    if grade:
        parts.append('<div class="gradebox">%s<div><div class="kicker">Security grade</div><p>%s</p></div></div>' % (
            grade_svg(grade), esc(grade["verdict"])))
    parts.append("</div></header>")
    parts.append('<nav class="toc">%s</nav><main>' % "".join('<a href="#%s">%s</a>' % (a, esc(n)) for a, n in NAV))

    # 1 Summary
    kpis = [("Wi-Fi networks", num(sm["wifi"]), theme.WIFI_COLOR,
             "%s on 5 GHz · %s on 6 GHz" % (num(sm["band_5"]), num(sm["band_6"]))),
            ("Bluetooth", num(sm["bluetooth"]), theme.BLE_COLOR, "%s private addresses" % num(sm["private_bt"])),
            ("Alerts", num(sm["alerts"]), theme.RED, "%s detections in all" % num(sm["detections"])),
            ("At risk", num(sm["at_risk"]), theme.AMBER, "%s of Wi-Fi open, WEP or WPA" % pct(sm["at_risk"],
                                                                                            sm["wifi"])),
            ("Distance", metres(r.distance_m), theme.GOLD, "avg %s · top %s" % (kmh(sm["avg_kmh"]),
                                                                                kmh(sm["top_kmh"]))),
            ("Duration", analysis.clock(r.duration), "var(--text)", "%s moving" % analysis.clock(r.moving_s)),
            ("Found per km", "{:,.0f}".format(sm["per_km"]) if sm["per_km"] else "—", theme.CYAN,
             "new devices per kilometre"),
            ("Unique names", num(sm["names"]), theme.VIOLET, "%s makers identified" % num(sm["makers"]))]
    body = ['<div class="kpis">%s</div>' % "".join(
        '<div class="kpi" style="--c:%s"><span>%s</span><b>%s</b><small>%s</small></div>' % (c, esc(n), esc(v),
                                                                                            esc(s))
        for n, v, c, s in kpis)]
    findings = r.findings()
    counts = {lv: sum(1 for f in findings if f[0] == lv) for lv in FINDING_NAMES}
    body.append(card("Key findings", '<div class="tally">%s</div><ol class="findings">%s</ol>' % (
        "".join(pill("%d %s" % (counts[lv], FINDING_NAMES[lv].lower()), FINDING_COLORS[lv])
                for lv in FINDING_NAMES if counts[lv]),
        "".join('<li class="f-%s"><span class="sev" style="--c:%s">%s</span><span class="ft">%s</span>'
                '<span class="fw">%s</span></li>' % (lv, FINDING_COLORS[lv], FINDING_NAMES[lv], esc(t), esc(tab))
                for lv, t, tab in findings)), "most important first"))
    parts.append(section("summary", 1, "Executive summary", "The drive in numbers, and what stands out.",
                         "".join(body)))

    # 2 Route
    stats = [("Distance", metres(r.distance_m)), ("Moving", analysis.clock(r.moving_s)),
             ("Average", kmh(sm["avg_kmh"])), ("Top", kmh(sm["top_kmh"])),
             ("Started", when(r.started, "%H:%M:%S")), ("Ended", when(r.ended, "%H:%M:%S")),
             ("Pieces", num(len(r.route)))]
    ramp = "".join('<i style="background:%s"></i>' % heat_color(k / 7.0) for k in range(8))
    parts.append(section("route", 2, "Route", "Where you drove, coloured by how much was new along each stretch, "
                         "with every alert pinned where it was heard.",
                         '<div class="card flush">%s<div class="strip">%s</div><div class="mapkey">'
                         '<span class="ramp">quiet %s busy</span>%s</div></div>' % (
                             picture_html(picture) or route_svg(r),
                             "".join("<div><span>%s</span><b>%s</b></div>" % (esc(k), esc(v)) for k, v in stats),
                             ramp, key([("Alert or detection", theme.RED), ("2.4 GHz", theme.BAND_24),
                                        ("5 GHz", theme.BAND_5), ("6 GHz", theme.BAND_6),
                                        ("Bluetooth", theme.BLE_COLOR)]))))

    # 3 Activity
    busy = r.busiest()
    parts.append(section("activity", 3, "Activity", "How discovery built up over the drive.", "".join([
        card("Found over the drive", curve_svg(r.discovery()) + key([("Wi-Fi", theme.WIFI_COLOR),
                                                                     ("Bluetooth (stacked)", theme.BLE_COLOR)]),
             "running total"),
        card("New devices per %s" % analysis.span_name(r.bin_seconds).replace("one ", ""), timeline_svg(r.timeline) +
             key([("Wi-Fi", theme.WIFI_COLOR), ("Bluetooth", theme.BLE_COLOR), ("Alert", theme.RED)]),
             "busiest: %s new at %s" % (num(busy[1]), when(busy[0], "%H:%M")) if busy else "")])))

    # 4 Security
    score_rows = [(n, SECURITY_SCORE.get(n, 0), security_color(n), "%d pts" % SECURITY_SCORE.get(n, 0))
                  for n in SECURITY_ORDER]
    notes = "".join('<tr><td><b style="color:%s">%s</b></td><td class="n">%s</td><td>%s</td></tr>' % (
        security_color(n), esc(n), num(v), esc(SECURITY_NOTES[n])) for n, v in sec)
    flags = [("Hidden name", sm["hidden"], theme.MUTED), ("WPS on", sm["wps"], theme.AMBER),
             ("TKIP only", sum(1 for d in wifi if d.flags.get("tkip")), theme.RED),
             ("Ad hoc", sum(1 for d in wifi if d.flags.get("adhoc")), theme.CYAN),
             ("Private (random) BSSID", sum(1 for d in wifi if d.random), theme.VIOLET)]
    risky = r.risky()[:300]
    sec_body = ['<div class="two">',
                card("Security of every Wi-Fi network", '<div class="ringrow">%s<div class="lgs">%s</div></div>' % (
                    ring_svg(sec_segments, num(len(wifi)), "networks"), legend(sec_segments))),
                card("How the grade is worked out", bars_html(score_rows) +
                     '<p class="muted">Each network scores what its security is worth, less 10 for WPS and 15 for '
                     'TKIP. The grade is the average: A from 85, B from 72, C from 58, D from 42.</p>',
                     "%s · %d / 100" % (grade["letter"], grade["score"]) if grade else ""),
                "</div>",
                card("What each kind means", '<table class="t notes"><tbody>%s</tbody></table>' % notes),
                '<div class="two">',
                card("Flags", bars_html([f for f in flags if f[1]], "No flags raised")),
                card("What the names say", bars_html([(k, n, theme.AMBER if k == "Factory name" else theme.BLUE)
                                                      for k, n in r.name_kinds()], "No telling names"),
                     "from the name only, so a hint"),
                "</div>"]
    if risky:
        sec_body.append(card("Networks worth a look", table(
            ("Name", "Address", "Security", "Why", "Best", "Seen", "Vendor"),
            [[d.name or "(hidden)", (d.mac, None), (d.security, security_color(d.security)), (why, theme.AMBER),
              ("%d dBm" % d.best if d.best is not None else "", theme.rssi_color(d.best),
               d.best if d.best is not None else -999), ("%d×" % d.count, None, d.count), d.vendor]
             for d, why in risky], numeric=(4, 5)), "%s networks · open, broken encryption or WPS on" % num(
            len(r.risky()))))
    parts.append(section("security", 4, "Security", "How the networks along the route protect themselves.",
                         "".join(sec_body)))

    # 5 Spectrum
    band_rows = [("%s GHz" % b, n, theme.BAND_COLORS.get(b, theme.MUTED)) for b, n in r.bands() if b != "?"]
    band_rows += [("Bluetooth LE", sm["ble"], theme.BLE_COLOR), ("Bluetooth classic", sm["classic"], theme.BT_COLOR),
                  ("Cell towers", sm["cells"], theme.MUTED)]
    spread = r.signal_spread()
    parts.append(section("spectrum", 5, "Spectrum", "Bands, channels and how strong the signals were.", "".join([
        '<div class="two">',
        card("Bands and Bluetooth", bars_html([b for b in band_rows if b[1]])),
        card("Signal strength", bars_html([(name, n, theme.rssi_color(floor + 5 if floor > -999 else -95))
                                           for name, n, floor in spread]), "best reading of each network, in dBm"),
        "</div>",
        card("Channels", '<div class="three">%s</div>' % "".join(
            columns_svg(r.channels(b), theme.BAND_COLORS[b], "%s GHz" % b, 320 if b == "2.4" else 480)
            for b in ("2.4", "5", "6")),
             "networks on each channel")])))

    # 6 Networks
    travel = r.travelled(25)
    net_body = ['<div class="two">',
                card("Most common network names", bars_html(
                    [(n["name"], n["aps"], security_color(n["security"])) for n in r.top_names(15)]),
                    "access points each"),
                card("Most seen devices", bars_html(
                    [(d.name or d.mac, d.count, theme.device_color(d.kind, d.band), "%d×" % d.count)
                     for d in r.most_seen(limit=15)]), "times logged"),
                card("Strongest networks", bars_html(
                    [(d.name or "(hidden) %s" % d.mac[-8:], 100 + d.best, theme.rssi_color(d.best), "%d dBm" % d.best)
                     for d in r.strongest(limit=15)]), "closest to the road"),
                card("Travelled with you", bars_html(
                    [(d.name or d.mac, int(d.spread), theme.RED if d.detection else theme.AMBER, metres(d.spread))
                     for d in travel[:15]], "Nothing stayed with you on this drive."),
                    "heard this far apart"),
                "</div>"]
    if travel:
        net_body.append(card("Heard over distance", table(
            ("Name", "Address", "Type", "Heard over", "For", "Detection", "Vendor"),
            [[d.name or "—", d.mac, analysis.KIND_NAMES.get(d.kind, d.kind), (metres(d.spread), None, d.spread),
              (analysis.clock(d.seconds), None, d.seconds),
              (d.detection["label"], category_color(d.detection["category"])) if d.detection else "",
              d.vendor] for d in travel], numeric=(3, 4)),
            "over %d m for over %d min: buses, other cars, phones, and anything following" % (
                analysis.TRAVEL_MIN_M, analysis.TRAVEL_MIN_S // 60)))
    parts.append(section("networks", 6, "Networks and devices", "What was everywhere, what was close, and what kept "
                         "up with you.", "".join(net_body)))

    # 7 Vendors
    rnd, total = r.random_share((BLE, BT))
    wr, wt = r.random_share((WIFI,))
    blocks = {}
    for d in r.devices.values():
        if d.random or d.kind == "CELL":
            continue
        b = blocks.setdefault(d.mac.upper()[:8], {"vendor": d.vendor, "wifi": 0, "bt": 0, "names": {}})
        b["wifi" if d.kind == WIFI else "bt"] += 1
        if d.name:
            b["names"][d.name] = b["names"].get(d.name, 0) + 1
    oui_rows = sorted(blocks.items(), key=lambda kv: -(kv[1]["wifi"] + kv[1]["bt"]))[:40]
    parts.append(section("vendors", 7, "Vendors", "Who made the hardware, from the address blocks (OUI) it uses.",
                         "".join([
                             '<div class="two">',
                             card("Wi-Fi makers", bars_html([(v, n, theme.WIFI_COLOR) for v, n in r.vendors((WIFI,), 15)],
                                                            "No vendor list on this computer"), "access points"),
                             card("Bluetooth makers", bars_html([(v, n, theme.BLE_COLOR)
                                                                 for v, n in r.vendors((BLE, BT), 15)],
                                                                "No vendor list on this computer"), "devices"),
                             "</div>",
                             '<p class="muted">%s of %s Bluetooth devices (%s) and %s of %s access points used a '
                             'private address, which hides the maker on purpose.</p>' % (
                                 num(rnd), num(total), pct(rnd, total), num(wr), num(wt)),
                             card("Address blocks seen most", table(
                                 ("OUI", "Vendor", "Wi-Fi", "Bluetooth", "Most common name"),
                                 [[(k, None), (b["vendor"], theme.FAINT if b["vendor"] == UNKNOWN else None),
                                   (b["wifi"] or "", theme.WIFI_COLOR, b["wifi"]),
                                   (b["bt"] or "", theme.BLE_COLOR, b["bt"]),
                                   max(b["names"], key=b["names"].get) if b["names"] else ""]
                                  for k, b in oui_rows], numeric=(2, 3)))])))

    # 8 Detections
    conf_color = {"high": theme.RED, "medium": theme.AMBER, "low": theme.MUTED}
    kinds = {}
    for a in r.alerts:
        g = kinds.setdefault(a["category"], [a["label"], 0])
        g[1] += 1
    det_rows = []
    for a in r.alerts[:500]:
        det_rows.append([(when(a["first"], "%H:%M:%S"), theme.RED if a["alert"] else None, a["first"] or 0),
                         ("ALERT" if a["alert"] else "Detection", theme.RED if a["alert"] else theme.MUTED),
                         (a["label"] + (" · following" if a["following"] else ""), category_color(a["category"])),
                         a["name"] or "—", (a["address"], None), (a["confidence"], conf_color.get(a["confidence"]),
                                                                  {"high": 3, "medium": 2}.get(a["confidence"], 1)),
                         ("%d×" % a["count"], None, a["count"]),
                         ("%d dBm" % a["best"] if a["best"] is not None else "", theme.rssi_color(a["best"]),
                          a["best"] if a["best"] is not None else -999),
                         "%.5f, %.5f" % (a["lat"], a["lon"]) if a["lat"] is not None else "—",
                         ("Live log" if a["source"] == "live" else "Signatures",
                          theme.GREEN if a["source"] == "live" else theme.MUTED),
                         (a["evidence"], theme.MUTED)])
    det_body = (card("By kind", bars_html([(v[0], v[1], category_color(k)) for k, v in
                                           sorted(kinds.items(), key=lambda kv: -kv[1][1])])) +
                card("Every alert and detection", table(
                    ("Time", "Level", "Kind", "Name", "Address", "Confidence", "Seen", "Best", "Where", "From",
                     "Evidence"), det_rows, "small", numeric=(6, 7)),
                    "%s in all · click a heading to sort" % num(len(r.alerts)))
                if r.alerts else card("Alerts and detections", '<p class="muted">Nothing flagged on this drive.</p>'))
    parts.append(section("detections", 8, "Detections", "Surveillance gear, trackers and other signatures, from the "
                         "live Drive Alerts and Recon logs and the Recon signatures run over the whole log.", det_body))

    # 9 Inventory
    devices = sorted(r.devices.values(), key=lambda d: -d.count)
    shown = devices[:INVENTORY_LIMIT]
    inv_rows = []
    for d in shown:
        inv_rows.append('<tr data-k="%s">%s</tr>' % ("wifi" if d.kind == WIFI else "cell" if d.kind == "CELL" else "bt",
                                                     "".join(cell(c, i in (5, 7, 8)) for i, c in enumerate([
            (analysis.KIND_NAMES.get(d.kind, d.kind), theme.device_color(d.kind, d.band)),
            (d.name or ("(hidden)" if d.kind == WIFI else "—"),
             category_color(d.detection["category"]) if d.detection else None),
            (d.mac, None), (d.vendor, theme.FAINT if d.vendor in (RANDOM, UNKNOWN) else None),
            (d.security, security_color(d.security) if d.security else None),
            (d.channel or "", None, d.channel or 0),
            ("%s GHz" % d.band if d.band else "", theme.BAND_COLORS.get(d.band)),
            ("%d" % d.best if d.best is not None else "", theme.rssi_color(d.best),
             d.best if d.best is not None else -999),
            (d.count, None, d.count), (when(d.first, "%H:%M:%S"), None, d.first or 0),
            (metres(d.spread) if d.spread >= 50 else "", theme.AMBER if d.travelled else None, d.spread)]))))
    inv = ('<div class="tools"><input id="q" type="search" placeholder="Search name, address, vendor, security…" '
           'oninput="qmFilter()"><div class="seg">%s</div><span id="count" class="muted"></span></div>'
           '<div class="tw tall"><table class="t sortable small" id="inv"><thead><tr>%s</tr></thead><tbody>%s'
           '</tbody></table></div>%s' % (
               "".join('<button type="button" data-f="%s"%s onclick="qmKind(this)">%s</button>' % (
                   f, ' class="on"' if f == "all" else "", n)
                   for f, n in (("all", "All"), ("wifi", "Wi-Fi"), ("bt", "Bluetooth"))),
               "".join('<th%s>%s</th>' % (' class="n"' if i in (5, 7, 8) else "", h) for i, h in enumerate(
                   ("Type", "Name", "Address", "Vendor", "Security", "Ch", "Band", "Best dBm", "Seen", "First",
                    "Heard over"))),
               "".join(inv_rows),
               '<p class="muted">Showing the %s most seen of %s devices.</p>' % (num(len(shown)), num(len(devices)))
               if len(devices) > len(shown) else ""))
    parts.append(section("inventory", 9, "Device inventory", "Every radio heard, most seen first. Search, filter, "
                         "and click a heading to sort.", card("All devices", inv, "%s devices" % num(len(devices)))))

    # 10 Method
    method = [
        ("Source", "WiGLE CSV logs (%s rows from %d file%s), matched by time with the Drive Alerts and Recon logs "
                   "saved beside them%s." % (num(r.rows), len(r.files), "" if len(r.files) == 1 else "s",
                                             " (%s)" % ", ".join(p.name for p in r.alert_files[:3])
                                             if r.alert_files else "")),
        ("One device, one row", "Every sighting of the same address is merged. Its likely place is the "
                                "signal-weighted centre of where it was heard, closer to the truth than the single "
                                "strongest reading."),
        ("Route", "GPS fixes kept every %d m; a gap over %d minutes or a jump faster than %d m/s starts a new piece. "
                  "Top speed is the 98th percentile, so one bad fix cannot set it." % (
                      analysis.ROUTE_STEP_M, analysis.GAP_SECONDS // 60, analysis.JUMP_MPS)),
        ("Travelled with you", "Heard over more than %d m for more than %d minutes." % (
            analysis.TRAVEL_MIN_M, analysis.TRAVEL_MIN_S // 60)),
        ("Security grade", "The average of each network's score: WPA3 and Enterprise 100, WPA2/WPA3 88, OWE 80, "
                           "WPA2 70, WPA 25, WEP 5, Open 0; less 10 for WPS and 15 for TKIP."),
        ("Names", "Name kinds (factory, hotspot, vehicle...) are matched from the network name only, so they are "
                  "hints, not proof."),
        ("Detections", "Confidence says how strong the evidence is: a name match is a hint, a full signature is "
                       "strong. An alert is a detection that passed your Drive Alerts settings."),
        ("Listen-only", "Everything here was heard over the air. No network was joined, probed or sent to."),
    ]
    if r.skipped:
        method.insert(1, ("Left out", "%s rows had no position and are not counted." % num(r.skipped)))
    parts.append(section("method", 10, "Method and notes", "How the numbers above were worked out.",
                         card("", '<dl class="method">%s</dl>' % "".join(
                             "<div><dt>%s</dt><dd>%s</dd></div>" % (esc(k), esc(v)) for k, v in method))))

    parts.append('</main><footer><div>%s<span>Quartermaster Desktop %s · report %s · made %s</span></div>'
                 '<span>Listen-only: everything here was heard, nothing was joined or sent to.</span></footer>' % (
                     '<img src="%s" alt="">' % logo if logo else "", esc(__version__), esc(report_id),
                     when(time.time(), "%Y-%m-%d %H:%M")))
    parts.append(SCRIPT + "</body></html>")
    return "".join(parts)


def write_report(report, folder, picture=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(report.started or time.time()))
    path = folder / ("wardrive-report_%s.html" % stamp)
    tmp = path.with_suffix(".part")
    # The report has a light and a dark look of its own, so it is made in the original colours whatever the app wears.
    with theme.using(theme.DEFAULT):
        page = build(report, picture)
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(path)
    return path


HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Quartermaster Desktop">
<title>%(title)s</title><style>
:root{--bg:%(BG)s;--panel:%(PANEL)s;--raised:%(RAISED)s;--line:%(LINE)s;--text:%(TEXT)s;--muted:%(MUTED)s;
--faint:%(FAINT)s;--gold:%(GOLD)s;--row:#161a23;color-scheme:dark}
:root[data-theme=light]{--bg:#f4f5f8;--panel:#ffffff;--raised:#eef0f4;--line:#dde1e8;--text:#151821;
--muted:#5b6274;--faint:#8a91a3;--gold:#b07e00;--row:#f0f2f6;color-scheme:light}
@media (prefers-color-scheme:light){:root:not([data-theme=dark]){--bg:#f4f5f8;--panel:#ffffff;--raised:#eef0f4;
--line:#dde1e8;--text:#151821;--muted:#5b6274;--faint:#8a91a3;--gold:#b07e00;--row:#f0f2f6;color-scheme:light}}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--text);font:14px/1.5 Inter,"Noto Sans","DejaVu Sans",system-ui,sans-serif;
margin:0;-webkit-font-smoothing:antialiased}
main,.cover>*,.toc,footer{max-width:1180px;margin-left:auto;margin-right:auto}
.muted{color:var(--muted)} a{color:var(--gold)}
.cover{background:radial-gradient(1200px 400px at 85%% -10%%,rgba(245,179,1,.16),transparent 60%%),
linear-gradient(180deg,var(--panel),var(--bg));border-bottom:1px solid var(--line);padding:22px 24px 30px;
position:relative}
.brand{display:flex;gap:12px;align-items:center}.brand img{width:40px;height:40px}
.brand b{display:block;letter-spacing:3px;font-size:14px}.brand span{color:var(--muted);font-size:12px}
.theme{position:absolute;top:22px;right:24px;background:var(--raised);color:var(--text);border:1px solid var(--line);
border-radius:50%%;width:34px;height:34px;font-size:16px;cursor:pointer}
.hero{display:flex;gap:28px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:26px}
.ht{flex:1 1 520px}.kicker{color:var(--gold);font-size:11px;font-weight:700;letter-spacing:2px;
text-transform:uppercase}
h1{font-size:34px;line-height:1.15;margin:6px 0 6px;letter-spacing:-.5px}.sub{color:var(--muted);margin:0 0 16px;
font-size:15px}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin:0}.meta div{background:var(--raised);border:1px solid var(--line);
border-radius:8px;padding:5px 10px}.meta dt{color:var(--faint);font-size:10px;letter-spacing:1px;
text-transform:uppercase}.meta dd{margin:0;font-size:12.5px;font-weight:600;max-width:360px;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap}
.gradebox{display:flex;gap:16px;align-items:center;background:var(--panel);border:1px solid var(--line);
border-radius:16px;padding:14px 22px 14px 14px;max-width:420px}.gradebox p{margin:4px 0 0;font-weight:600}
svg .track{stroke:var(--line)} svg .big{font-size:26px;font-weight:800;fill:var(--text)}
svg .small{font-size:11px;fill:var(--muted)} svg .axis{font-size:11px;fill:var(--faint)}
svg .strong{fill:var(--text);font-weight:700} svg .grid{stroke:var(--line);stroke-dasharray:3 4}
svg .base{stroke:var(--line)}
.toc{position:sticky;top:0;z-index:5;display:flex;gap:2px;overflow-x:auto;padding:8px 16px;
background:color-mix(in srgb,var(--bg) 88%%,transparent);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);
max-width:none}
.toc a{color:var(--muted);text-decoration:none;font-weight:600;font-size:13px;padding:6px 11px;border-radius:7px;
white-space:nowrap}.toc a:hover,.toc a.on{color:var(--gold);background:var(--raised)}
main{padding:8px 24px 0}
section{padding:30px 0 6px;scroll-margin-top:52px}
.sh{display:flex;gap:14px;align-items:flex-start;margin-bottom:14px}.num{color:var(--gold);font-weight:800;
font-size:13px;border:1px solid var(--gold);border-radius:7px;padding:2px 7px;margin-top:4px}
h2{font-size:22px;margin:0;letter-spacing:-.3px}.lead{color:var(--muted);margin:2px 0 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:12px 0;
min-width:0}.card.flush{padding:0;overflow:hidden}
.ch{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:10px}
.ch:empty{display:none}h3{color:var(--gold);font-size:12px;letter-spacing:1.4px;text-transform:uppercase;margin:0}
.hint{color:var(--faint);font-size:12px;text-align:right}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px}.two .card{margin:0}
.two+.card,.card+.two{margin-top:12px}
.three{display:grid;grid-template-columns:2fr 3fr 3fr;gap:14px}.ct{color:var(--muted);font-weight:700;font-size:12px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px;position:relative;
overflow:hidden}.kpi:before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--c)}
.kpi span{color:var(--muted);font-size:10.5px;letter-spacing:1.2px;text-transform:uppercase;font-weight:700}
.kpi b{display:block;font-size:28px;line-height:1.2;color:var(--c);letter-spacing:-.5px}
.kpi small{color:var(--faint);font-size:12px}
.tally{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}
.pill{border:1px solid;border-radius:20px;padding:1px 9px;font-size:11.5px;font-weight:700}
.findings{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.findings li{display:flex;gap:12px;align-items:center;background:var(--raised);border:1px solid var(--line);
border-radius:9px;padding:8px 12px}
.sev{color:var(--c);border:1px solid var(--c);border-radius:5px;font-size:10px;font-weight:800;letter-spacing:1px;
text-transform:uppercase;width:62px;text-align:center;flex:none;padding:1px 0}
.ft{flex:1}.fw{color:var(--faint);font-size:12px;white-space:nowrap}
img.map,svg.map{width:100%%;display:block}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));border-top:1px solid var(--line)}
.strip div{padding:10px 16px;border-right:1px solid var(--line)}.strip div:last-child{border-right:none}
.strip span{display:block;color:var(--faint);font-size:10.5px;letter-spacing:1px;text-transform:uppercase}
.strip b{font-size:17px}
.mapkey{display:flex;gap:18px;flex-wrap:wrap;align-items:center;padding:10px 16px;border-top:1px solid var(--line);
color:var(--muted);font-size:12px}.ramp{display:flex;align-items:center;gap:6px}
.ramp i{width:14px;height:6px;border-radius:2px;display:inline-block;margin:0 -3px}
.key{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-top:6px}
.key i{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:6px;vertical-align:-1px}
svg.chart{width:100%%;height:auto;display:block}
.bars{width:100%%;border-collapse:collapse}.bars td{padding:3px 4px}
.bl{width:40%%;max-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bt div{height:9px;border-radius:5px}.bt{background:var(--line);border-radius:5px}
.bv{width:74px;text-align:right;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.ringrow{display:flex;gap:20px;align-items:center;flex-wrap:wrap}.lgs{flex:1;min-width:200px}
.lg{display:flex;gap:8px;align-items:center;margin:4px 0}.lg i{width:10px;height:10px;border-radius:3px}
.lg span{color:var(--muted);margin-left:auto;padding-left:16px;font-variant-numeric:tabular-nums}
.tw{overflow:auto;border:1px solid var(--line);border-radius:10px;max-height:520px}.tw.tall{max-height:680px}
.t{width:100%%;border-collapse:collapse;font-size:13px}.t.small{font-size:12px}
.t th{position:sticky;top:0;background:var(--raised);text-align:left;color:var(--muted);padding:7px 9px;
font-size:11px;letter-spacing:.8px;text-transform:uppercase;white-space:nowrap;border-bottom:1px solid var(--line)}
.sortable th{cursor:pointer;user-select:none}.sortable th:hover{color:var(--text)}
.sortable th[data-dir=asc]:after{content:" ▲";font-size:9px}.sortable th[data-dir=desc]:after{content:" ▼";font-size:9px}
.t td{padding:6px 9px;border-bottom:1px solid var(--row);vertical-align:top;white-space:nowrap}
.t td:last-child{white-space:normal;min-width:180px}.t tbody tr:hover{background:var(--raised)}
.t td:nth-child(n){font-variant-numeric:tabular-nums}.t th.n{text-align:right}
.notes td{border:none;padding:5px 9px}.notes td:first-child{white-space:nowrap}.n{text-align:right}
.tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.tools input{flex:1 1 280px;background:var(--raised);border:1px solid var(--line);color:var(--text);
border-radius:9px;padding:8px 12px;font:inherit}
.seg{display:flex;background:var(--raised);border:1px solid var(--line);border-radius:9px;padding:2px}
.seg button{background:none;border:none;color:var(--muted);font:inherit;font-weight:600;padding:5px 12px;
border-radius:7px;cursor:pointer}.seg button.on{background:var(--panel);color:var(--gold)}
.method{display:grid;grid-template-columns:1fr 1fr;gap:14px 28px;margin:0}.method dt{font-weight:700}
.method dd{margin:2px 0 0;color:var(--muted)}
footer{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;color:var(--faint);font-size:12px;
padding:28px 24px 40px;border-top:1px solid var(--line);margin-top:30px;max-width:1180px}
footer div{display:flex;gap:10px;align-items:center}footer img{width:22px;height:22px;opacity:.8}
@media (max-width:820px){.kpis{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}
.three{grid-template-columns:1fr}.method{grid-template-columns:1fr}h1{font-size:26px}main{padding:0 14px}
.fw{display:none}}
@media print{:root{--bg:#fff;--panel:#fff;--raised:#f3f4f7;--line:#d9dde4;--text:#111;--muted:#444;--faint:#777;
--gold:#8a6200;--row:#eee;color-scheme:light}.toc,.theme,.tools{display:none}.cover{background:none}
section{break-inside:auto;padding-top:14px}.card,.kpi,.findings li{break-inside:avoid}.tw,.tw.tall{max-height:none;
overflow:visible}body{font-size:12px}h1{font-size:26px}}
</style></head><body>"""

SCRIPT = """<script>
function qmTheme(){var r=document.documentElement,d=r.getAttribute('data-theme');
var dark=d?d==='dark':!matchMedia('(prefers-color-scheme: light)').matches;
r.setAttribute('data-theme',dark?'light':'dark');try{localStorage.setItem('qm-theme',r.getAttribute('data-theme'))}
catch(e){}}
(function(){try{var t=localStorage.getItem('qm-theme');if(t)document.documentElement.setAttribute('data-theme',t)}
catch(e){}})();
function val(td){if(!td)return '';var v=td.getAttribute('data-v');if(v!==null&&v!==''&&!isNaN(v))return +v;
var t=td.textContent.trim();var n=t.replace(/[,×%]/g,'');return (n!==''&&!isNaN(n))?+n:t.toLowerCase()}
document.querySelectorAll('table.sortable').forEach(function(tb){tb.querySelectorAll('th').forEach(function(th,i){
th.addEventListener('click',function(){var dir=th.getAttribute('data-dir')==='desc'?'asc':'desc';
tb.querySelectorAll('th').forEach(function(o){o.removeAttribute('data-dir')});th.setAttribute('data-dir',dir);
var body=tb.tBodies[0],rows=Array.prototype.slice.call(body.rows);
rows.sort(function(a,b){var x=val(a.cells[i]),y=val(b.cells[i]);if(typeof x!==typeof y){x=String(x);y=String(y)}
return (x<y?-1:x>y?1:0)*(dir==='asc'?1:-1)});rows.forEach(function(r){body.appendChild(r)})})})});
var kind='all';function qmKind(b){kind=b.getAttribute('data-f');
document.querySelectorAll('.seg button').forEach(function(o){o.classList.toggle('on',o===b)});qmFilter()}
function qmFilter(){var q=(document.getElementById('q')||{}).value||'';q=q.toLowerCase();var n=0;
var rows=document.querySelectorAll('#inv tbody tr');rows.forEach(function(r){
var ok=(kind==='all'||r.getAttribute('data-k')===kind)&&(!q||r.textContent.toLowerCase().indexOf(q)>=0);
r.style.display=ok?'':'none';if(ok)n++});var c=document.getElementById('count');
if(c)c.textContent=n.toLocaleString()+' of '+rows.length.toLocaleString()+' shown'}
qmFilter();
var links=document.querySelectorAll('.toc a');if('IntersectionObserver' in window){
var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){links.forEach(function(a){
a.classList.toggle('on',a.getAttribute('href')==='#'+e.target.id)})}})},{rootMargin:'-45% 0px -50% 0px'});
document.querySelectorAll('main section').forEach(function(s){io.observe(s)})}
</script>"""
