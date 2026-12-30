"""Local trip documents, saved-plan organization and offline preview checks."""

from datetime import datetime
from html import escape
import json
import math
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QMarginsF, QRectF, Qt, QUrl
from PySide6.QtGui import (QColor, QImage, QPageLayout, QPageSize, QPainter, QPainterPath,
                           QPdfWriter, QPen, QTextDocument)

from . import offline, theme
from .guidance import fmt_distance, fmt_duration


def atomic_write(path, data):
    """Keep the previous document until the replacement is complete."""
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".plan-", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8"))


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Invalid document")
    return data


def coordinates(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("Invalid position")
    lat, lon = map(float, value)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid position")
    return lat, lon


def load_draft(path):
    data = read_json(path)
    if not data:
        return None
    if data.get("version") != 1 or not isinstance(data.get("edit"), dict):
        raise ValueError("Unknown draft format")
    state = data["edit"]
    for key, default, choices in (("coverage", "complete", ("quick", "thorough", "complete")),
                                  ("route_style", "direct", ("direct", "detour", "max"))):
        state.setdefault(key, default)
        if state[key] not in choices:
            raise ValueError("Invalid draft route option")
    for key in ("name", "mode", "finish", "source", "notes", "rest_of"):
        if not isinstance(state.get(key), str):
            raise ValueError("Invalid draft field")
    for key in ("source", "rest_of"):
        name = state[key]
        if name and (Path(name).name != name or not name.endswith(".geojson") or "\\" in name):
            raise ValueError("Invalid draft file")
    for key in ("start", "end"):
        if state.get(key) is not None:
            state[key] = coordinates(state[key])
    state["stops"] = [coordinates(v) for v in state["stops"]]
    state["squares"] = [(int(a), int(b)) for a, b in state["squares"]]
    if state.get("corridor") is not None:
        a, b, width = state["corridor"]
        if not 0 < float(width) < 100000:
            raise ValueError("Invalid draft width")
        state["corridor"] = coordinates(a), coordinates(b), float(width)
    if not isinstance(state.get("labels"), dict) or not isinstance(state.get("sweep"), int):
        raise ValueError("Invalid draft")
    return state


def stop_list(start, stops, end):
    """Stable keys, including separate visits to the same stop."""
    rows = []
    if start is not None:
        rows.append(("start", "Start", start))
    for i, point in enumerate(stops, 1):
        rows.append((str(i), "Stop %d" % i, point))
    if end is not None:
        rows.append(("end", "End", end))
    return rows


def annotations(values, rows):
    out = {}
    for key, _, _ in rows:
        item = values.get(key) if isinstance(values, dict) else None
        if isinstance(item, dict):
            out[key] = {k: str(item.get(k) or "")[:limit] for k, limit in (("name", 80), ("note", 240))}
    return out


def short_date(path):
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%d %b %Y, %H:%M")
    except (OSError, ValueError, OverflowError):
        return "Unavailable"


def overview(plan, miles, speed, modified, stop_count):
    return (fmt_distance(plan.length, miles), fmt_duration(plan.length / speed), str(stop_count), modified)


def offline_status(points, folder):
    """Sample actual installed tiles using a private, read-only library on the worker."""
    library = offline.Library(folder)
    try:
        files = library.scan(force=True)
        if not files:
            return "Map files unreadable" if library.errors else "No offline maps installed"
        count = min(128, len(points))
        samples = [points[round(i * (len(points) - 1) / max(1, count - 1))] for i in range(count)]
        seen = {}
        found = 0
        for lat, lon in samples:
            for f in files:
                z = min(14, f.maxzoom)
                if z < 0 or z > 22:
                    continue
                x, y, _, _ = offline.tile_range((lon, lat, lon, lat), z)
                key = f.path, z, x, y
                if key not in seen:
                    seen[key] = f.covers(z, x, y) and bool(f.tile(z, x, y))
                if seen[key]:
                    found += 1
                    break
        return "%d / %d sampled positions have map tiles" % (found, len(samples))
    except (OSError, ValueError, sqlite3.Error, IndexError, OverflowError, KeyError):
        return "Could not read offline map data"
    finally:
        for f in library.files:
            f.close()


def _route_image(points):
    image = QImage(1200, 380, QImage.Format.Format_RGB32)
    image.fill(QColor("#f1f5f9"))
    if len(points) < 2:
        return image
    lats, lons = zip(*points)
    west, north = min(lons), max(lats)
    k = max(.001, math.cos(math.radians((north + min(lats)) / 2)))
    w, h = (max(lons) - west) * k, north - min(lats)
    scale = min(1130 / max(w, 1e-7), 310 / max(h, 1e-7))
    x0, y0 = (1200 - scale * w) / 2, (380 - scale * h) / 2
    line = QPainterPath()
    for i, (lat, lon) in enumerate(points):
        (line.lineTo if i else line.moveTo)(x0 + (lon - west) * scale * k, y0 + (north - lat) * scale)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#5236a0"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(line)
        for i, color, radius in ((0, "#087a61", 14), (-1, "#b7343b", 9)):
            lat, lon = points[i]
            painter.setBrush(QColor(color))
            painter.setPen(QPen(QColor("#ffffff"), 3))
            painter.drawEllipse(QRectF(x0 + (lon - west) * scale * k - radius, y0 + (north - lat) * scale - radius,
                                       2 * radius, 2 * radius))
    finally:
        painter.end()
    return image


def itinerary(name, summary, plan, miles, rows, labels, notes):
    """One self-contained Qt document for both preview and print."""
    doc = QTextDocument()
    doc.setDefaultFont(theme.ui_font(10))
    doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl("trip:sketch"), _route_image(plan.points))
    doc.setDefaultStyleSheet("body{color:#1c2940;font-size:10pt}"
                             "h1{font-size:20pt} h2{font-size:13pt;color:#5236a0} p{margin:5px 0}")
    parts = ["<body><p>QUARTERMASTER &nbsp; / &nbsp; TRIP ITINERARY</p>",
             "<h1>%s</h1>" % escape(name),
             "<p><b>%s &nbsp; / &nbsp; about %s &nbsp; / &nbsp; %s %s</b></p>" %
             (escape(summary[0]), escape(summary[1]), escape(summary[2]), "stop" if summary[2] == "1" else "stops"),
             '<p><img src="trip:sketch" width="440" height="139"></p>',
             "<p>Route sketch &nbsp; / &nbsp; Green start &nbsp; / &nbsp; Red finish</p>"]
    if notes:
        parts.append("<h2>Trip notes</h2><p>%s</p>" % escape(notes).replace("\n", "<br>"))
    if rows:
        parts.append("<h2>Stops</h2>")
    for key, caption, _ in rows:
        text = labels.get(key, {})
        title = " - ".join(filter(None, (caption, text.get("name"))))
        note = text.get("note", "")
        parts.append("<p><b>%s</b>%s</p>" % (escape(title), "<br>" + escape(note) if note else ""))
    if plan.turns:
        parts.append("<h2>Directions</h2>")
    for item in plan.turns:
        at = "Start" if item.kind == "depart" else fmt_distance(item.at, miles)
        parts.append("<p><b>%s</b> &nbsp; %s</p>" % (escape(at), escape(item.instruction())))
    doc.setHtml("".join(parts) + "</body>")
    return doc


def save_pdf(doc, path):
    from PySide6.QtCore import QIODevice, QSaveFile
    stream = QSaveFile(str(path))
    if not stream.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(stream.errorString())
    writer = QPdfWriter(stream)
    writer.setResolution(96)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(15, 16, 15, 16), QPageLayout.Unit.Millimeter)
    doc.print_(writer)
    del writer
    if not stream.commit():
        raise OSError(stream.errorString())
