"""What was around at one time and place: the question behind Device History > Time and place. No Qt in here.

Everything comes from the local history index (devicehistory.py), which keeps the time and the receiver's position of
every saved record. A time is a start and an end, a place a point and a radius; either may be left out. Only records
with their own time or position count: a log's summary of a signal is a range, not proof of one moment, so it is left
to the signal's full history.
"""

import math
from pathlib import Path
import re

from . import devicetypes
from .devicehistory import _check, _number, _page, protocol

OCCASION_GAP = 1800         # a longer silence than this at a place means you left and came back
OCCASION_LIMIT = 300
SPOT_LIMIT = 800
LOG_LIMIT = 12              # logs named per signal
TIMED = "o.record_type IN ('observation','summary_point')"
_PAIR = re.compile(r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*([NSns]?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*([EWew]?)\s*$")
_ENDINGS = re.compile(r"(\.wigle)?\.(csv|jsonl)(\.gz)?$", re.I)


def read_place(text):
    """(lat, lon) from "40.01020, -83.00580" or "40.0102 N 83.0058 W", or None."""
    found = _PAIR.match(str(text or ""))
    if not found:
        return None
    lat, lon = float(found[1]), float(found[3])
    if found[2].upper() == "S":
        lat = -abs(lat)
    if found[4].upper() == "W":
        lon = -abs(lon)
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def log_name(path):
    """A log's file name without what every log's name has, so that a narrow column still shows which one it is."""
    name = Path(str(path or "")).name
    return re.sub(r"^quartermaster_(?=\d)", "", _ENDINGS.sub("", name)) or name


def _log_order(log):
    """The recording itself before its companions, and one that can still be opened before one that is gone."""
    name = Path(log["path"]).name.lower()
    return (not log["present"], ".summary." in name or ".nofix." in name, not name.startswith("quartermaster_"), name)


def _span(start, end):
    start, end = (None if v is None else _number(v) for v in (start, end))
    if start is not None and end is not None and start > end:
        raise ValueError("The start time must be before the end time.")
    return start, end


def _when(start, end):
    parts, values = ["o.epoch IS NOT NULL"] if start is not None or end is not None else [], []
    if start is not None:
        parts.append("o.epoch>=?")
        values.append(start)
    if end is not None:
        parts.append("o.epoch<=?")
        values.append(end)
    return parts, values


def _where(center, indexed=True):
    """The place as SQL. A box first, which the position index answers, then the true distance. `indexed` False keeps
    SQLite off that index: a short time is the smaller set."""
    if center is None:
        return [], []
    lat, lon, radius = (_number(v) for v in center)
    if lat is None or lon is None or radius is None or not -90 <= lat <= 90 or not -180 <= lon <= 180 or radius <= 0:
        raise ValueError("Choose a place on the map and a distance around it.")
    high = radius / 110000
    plus = "" if indexed else "+"
    parts, values = ["%so.lat BETWEEN ? AND ?" % plus], [max(-90, lat - high), min(90, lat + high)]
    wide = high / max(0.01, math.cos(math.radians(min(89.0, abs(lat) + high))))
    if abs(lat) + high < 89 and -180 <= lon - wide and lon + wide <= 180:    # the poles and the date line: distance only
        parts.append("+o.lon BETWEEN ? AND ?")
        values.extend((lon - wide, lon + wide))
    parts.append("distance_m(o.lat,o.lon,?,?)<=?")
    values.extend((lat, lon, radius))
    return parts, values


def _kind(kind, alias):
    if str(kind or "").lower() == "bluetooth":
        return alias + ".kind IN ('BLE','BT')", []
    if not kind or str(kind).lower() in ("all", "any"):
        return "1", []
    canonical = protocol(kind)
    if not canonical:
        raise ValueError("Unknown radio protocol")
    return alias + ".kind=?", [canonical]


def around(store, start=None, end=None, center=None, *, kind="", text="", source_id=None, limit=200, offset=0,
           cancel=None):
    """Every signal recorded in a time range, near a place, or both.

    {"rows": [device], "total", "wifi", "bluetooth", "records", "logs": [log], "spots": [place], "nearest": epoch}.
    A row is the signal's line in the index plus here_first, here_last, here_records, here_rssi, here_lat, here_lon,
    here_id (its strongest record there) and here_logs (the logs that hold those records). `total` counts what matches
    kind, text and source_id; the other counts are of everything there. `nearest` is set when nothing was recorded."""
    start, end = _span(start, end)
    if start is None and end is None and center is None:
        raise ValueError("Choose a time, a place or both.")
    limit, offset = _page(limit, offset)
    result = {"rows": [], "total": 0, "offset": offset, "limit": limit, "wifi": 0, "bluetooth": 0, "records": 0,
              "logs": [], "spots": [], "nearest": None, "first": None, "last": None}
    short = start is not None and end is not None and end - start <= 7 * 86400
    times, values = _when(start, end)
    places, more = _where(center, indexed=not short)
    with store._connection(cancel=cancel) as con:
        if con is None:
            return result
        con.execute("CREATE TEMP TABLE hits AS SELECT o.id,o.kind,o.address,o.epoch,o.rssi,o.lat,o.lon "
                    "FROM observations o WHERE " + " AND ".join([*times, *places, TIMED]), (*values, *more))
        con.execute("CREATE INDEX temp.hits_device ON hits(kind,address)")
        whole = con.execute("SELECT COUNT(*) AS n,MIN(epoch) AS first,MAX(epoch) AS last FROM hits").fetchone()
        result.update(records=whole["n"], first=whole["first"], last=whole["last"])
        if not whole["n"]:
            result["nearest"] = _nearest(con, start, end, center)
            return result
        for row in con.execute("SELECT kind,COUNT(*) AS n FROM (SELECT DISTINCT kind,address FROM hits) GROUP BY kind"):
            result["wifi" if row["kind"] == "WIFI" else "bluetooth"] += row["n"]
        names = {}
        for row in con.execute("SELECT r.source_id,COUNT(DISTINCT h.kind||h.address) AS devices,COUNT(DISTINCT h.id) AS records,"
                               "MIN(h.epoch) AS first,MAX(h.epoch) AS last,s.path,s.present FROM hits h "
                               "JOIN refs r ON r.observation_id=h.id JOIN sources s ON s.id=r.source_id GROUP BY r.source_id"):
            names[row["source_id"]] = dict(row, id=row["source_id"], present=bool(row["present"]), name=log_name(row["path"]))
        result["logs"] = sorted(names.values(), key=lambda log: (log["first"] is None, -(log["first"] or 0), _log_order(log)))
        sort, args = _kind(kind, "d")
        searched, words = store._identity_search(text, store._search_ready(con))
        args.extend(words)
        only = ""
        if source_id is not None:
            only = (" AND EXISTS(SELECT 1 FROM hits x JOIN refs r ON r.observation_id=x.id WHERE x.kind=g.kind "
                    "AND x.address=g.address AND r.source_id=?)")
            args.append(int(source_id))
        ready = store._types_ready(con)
        grouped = ("WITH g AS (SELECT kind,address,COUNT(*) AS here_records,MIN(epoch) AS here_first,MAX(epoch) AS here_last,"
                   "MAX(rssi) AS here_rssi FROM hits GROUP BY kind,address) ")
        joined = " FROM g JOIN devices d ON d.kind=g.kind AND d.address=g.address WHERE " + sort + " AND " + searched + only
        result["total"] = con.execute(grouped + "SELECT COUNT(*)" + joined, args).fetchone()[0]
        rows = con.execute(grouped + "SELECT d.*,g.here_records,g.here_first,g.here_last,g.here_rssi" + joined +
                           " ORDER BY g.here_rssi IS NULL,g.here_rssi DESC,g.here_first,d.kind,d.address LIMIT ? OFFSET ?",
                           (*args, limit, offset)).fetchall()
        for saved in rows:
            _check(cancel)
            row = devicetypes.decorate(saved, ready)
            best = con.execute("SELECT id,lat,lon FROM hits WHERE kind=? AND address=? "
                               "ORDER BY rssi IS NULL,rssi DESC,epoch LIMIT 1", (row["kind"], row["address"])).fetchone()
            row.update(here_id=best["id"], here_lat=best["lat"], here_lon=best["lon"])
            ids = [r[0] for r in con.execute("SELECT DISTINCT r.source_id FROM hits h JOIN refs r ON r.observation_id=h.id "
                                             "WHERE h.kind=? AND h.address=?", (row["kind"], row["address"]))]
            row["here_logs"] = sorted((names[i] for i in ids), key=_log_order)[:LOG_LIMIT]
            row["here_logs_total"] = len(ids)
            result["rows"].append(row)
        result["spots"] = [dict(r) for r in con.execute(
            "SELECT AVG(lat) AS lat,AVG(lon) AS lon,COUNT(*) AS records,MIN(epoch) AS epoch FROM hits WHERE lat IS NOT NULL "
            "GROUP BY ROUND(lat,4),ROUND(lon,4) ORDER BY epoch LIMIT ?", (SPOT_LIMIT,))]
    return result


def _nearest(con, start, end, center):
    """The recorded moment closest to an empty time range, at that place when there is one."""
    if start is None and end is None:
        return None
    places, values = _where(center)
    where = " AND ".join([*places, TIMED, "o.epoch IS NOT NULL"])
    found = []
    for edge, compare, way in ((start, "<", "MAX"), (end, ">", "MIN")):
        if edge is not None:
            value = con.execute("SELECT %s(o.epoch) FROM observations o WHERE %s AND o.epoch%s?" % (way, where, compare),
                                (*values, edge)).fetchone()[0]
            if value is not None:
                found.append((abs(value - edge), value))
    return min(found)[1] if found else None


def occasions(store, center, cancel=None):
    """The separate times you were near a place, newest first: [{"first", "last", "devices", "records", "log"}] as
    "rows", with their "total". Records more than half an hour apart belong to different occasions."""
    places, values = _where(center)
    result = {"rows": [], "total": 0}
    with store._connection(cancel=cancel) as con:
        if con is None:
            return result
        con.execute("CREATE TEMP TABLE stays AS WITH near AS (SELECT o.id,o.kind,o.address,o.epoch FROM observations o WHERE " +
                    " AND ".join([*places, TIMED, "o.epoch IS NOT NULL"]) + "), marked AS (SELECT *,"
                    "epoch-LAG(epoch) OVER(ORDER BY epoch,id) AS quiet FROM near) "
                    "SELECT id,kind,address,epoch,SUM(quiet IS NULL OR quiet>?) OVER(ORDER BY epoch,id) AS stay FROM marked",
                    (*values, OCCASION_GAP))
        result["total"] = con.execute("SELECT COUNT(DISTINCT stay) FROM stays").fetchone()[0]
        for row in con.execute("SELECT stay,MIN(epoch) AS first,MAX(epoch) AS last,COUNT(DISTINCT kind||address) AS devices,"
                               "COUNT(*) AS records,MIN(id) AS id FROM stays GROUP BY stay ORDER BY stay DESC LIMIT ?",
                               (OCCASION_LIMIT,)).fetchall():
            _check(cancel)
            logs = [dict(r, present=bool(r["present"])) for r in con.execute(
                "SELECT s.path,s.present FROM refs r JOIN sources s ON s.id=r.source_id WHERE r.observation_id=?", (row["id"],))]
            result["rows"].append(dict(row, log=min(logs, key=_log_order)["path"] if logs else ""))
    return result


def latest(store, cancel=None):
    """The time span of the newest log that holds records: {"first", "last", "path"}, or None."""
    with store._connection(cancel=cancel) as con:
        if con is None:
            return None
        row = con.execute("SELECT o.epoch,r.source_id FROM observations o JOIN refs r ON r.observation_id=o.id "
                          "WHERE o.epoch IS NOT NULL AND " + TIMED + " ORDER BY o.epoch DESC LIMIT 1").fetchone()
        if row is None:
            return None
        return dict(con.execute("SELECT first,last,path FROM sources WHERE id=?", (row["source_id"],)).fetchone())


def routes(store, cancel=None):
    """Where the saved drives went, for the map to choose a place on: [[(lat, lon)]]. Read from the cache of routes the
    Alerts map keeps; only new logs are read from disk."""
    from . import tracks
    paths = [path for path in store.discover() if path.lower().endswith((".wigle.csv", ".wigle.csv.gz"))]
    _check(cancel)
    pieces = tracks.collect(store.root, paths, prune=False)
    return [[(p[0], p[1]) for p in piece] for track in pieces.values() for piece in track if len(piece) > 1]


def source_record(store, row, cancel=None):
    """The log line behind a result, checked against the file as it is now: (record, answer of verified_source)."""
    from .devicehistorypage import verified_source
    found = store.record(row["kind"], row["address"], row["here_id"], cancel=cancel)["row"]
    if found is None:
        return row, {"ready": False, "error": "This record is no longer in the index."}
    logs = [log["path"] for log in row.get("here_logs", ()) if log["present"]]
    held = {ref["source"]: ref for ref in found.get("provenance", ())}
    chosen = next((held[path] for path in logs if path in held), None)
    if chosen:
        found.update(chosen)
    if not found.get("source_present"):
        return found, {"ready": False, "error": "That log is no longer on this computer. Its records stay in the index."}
    return found, verified_source(store, found, cancel)
