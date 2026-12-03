"""More of what an aircraft is, looked up online for the plane you pick: where its flight goes (origin and
destination airports, the airline), and a photo of the aircraft itself with its photographer's credit.

ADS-B never says where a flight comes from or goes. The route comes from adsbdb.com, a free open database of flight
routes by callsign and of aircraft by ICAO address. The photo comes from planespotters.net's public photo API, which
asks that the photographer is named and the photo links back; both are shown under it.

- Only the plane you pick is looked up, one question at a time, and each answer is kept on disk: a route for a day
  (flights keep their numbers), an aircraft and its photo for a month. Nothing is asked twice in that time.
- Only the ICAO address or the callsign is sent: the plane's, never where you are.
- Turned off in Settings > Aircraft ("Look up routes and photos online"), and with no network it simply says
  nothing more. A site that answers in another shape than expected gives nothing, never an error on screen.

No Qt here.
"""

import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .oui import DATA

FOLDER = DATA / "airinfo"
ROUTE_URL = "https://api.adsbdb.com/v0/callsign/%s"
AIRCRAFT_URL = "https://api.adsbdb.com/v0/aircraft/%s"
PHOTO_URL = "https://api.planespotters.net/pub/photos/hex/%s"
ROUTE_KEEP = 24 * 3600
AIRCRAFT_KEEP = 30 * 24 * 3600
MISS_KEEP = 6 * 3600         # "not known" is asked again after this
RETRY_SECONDS = 300          # a site that could not be reached is asked again after this
GAP_SECONDS = 1.5            # between two questions to the same site
TIMEOUT = 12
MAX_PHOTO = 2 * 1024 * 1024
USER_AGENT = "QuartermasterDesktop/%s (+https://github.com/valleytechsolutions/quartermaster-desktop)" % __version__
_HEX = re.compile(r"^[0-9a-f]{6}$")
_CALLSIGN = re.compile(r"^[A-Z0-9]{2,8}$")
_ICAO_AIRPORT = re.compile(r"^[A-Z0-9]{3,4}$")


def allowed(prefs):
    return os.environ.get("QMDESK_OFFLINE") != "1" and bool(prefs.get("sky_online", True))


def _fetch(url, limit=256 * 1024):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:
            return reply.status, reply.read(limit + 1)
    except urllib.error.HTTPError as error:
        # An answer all the same: 404 is adsbdb's "not known", which is kept as such.
        return error.code, b""


def _text(value, limit=80):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def airport(data):
    """{"name", "code", "city", "country", "lat", "lon"} from an adsbdb airport, or None."""
    if not isinstance(data, dict):
        return None
    name = _text(data.get("name"))
    icao = _text(data.get("icao_code"), 4).upper()
    iata = _text(data.get("iata_code"), 3).upper()
    if not name and not icao:
        return None
    code = iata or icao
    return {"name": name, "code": code if _ICAO_AIRPORT.match(code or "") else "", "icao": icao,
            "city": _text(data.get("municipality")), "country": _text(data.get("country_name")),
            "lat": _number(data.get("latitude")), "lon": _number(data.get("longitude"))}


def read_route(body):
    """{"airline", "origin", "destination", "via"} from adsbdb's answer for a callsign, or None."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    route = (data.get("response") or {}).get("flightroute") if isinstance(data, dict) and \
        isinstance(data.get("response"), dict) else None
    if not isinstance(route, dict):
        return None
    origin, destination = airport(route.get("origin")), airport(route.get("destination"))
    if origin is None and destination is None:
        return None
    airline = route.get("airline") if isinstance(route.get("airline"), dict) else {}
    via = airport(route.get("midpoint"))
    return {"airline": _text(airline.get("name")), "airline_country": _text(airline.get("country")),
            "origin": origin, "destination": destination, "via": via}


def read_aircraft(body):
    """{"type", "maker", "registration", "owner", "country", "photo"} from adsbdb's answer for an address, or None."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    item = (data.get("response") or {}).get("aircraft") if isinstance(data, dict) and \
        isinstance(data.get("response"), dict) else None
    if not isinstance(item, dict):
        return None
    out = {"type": _text(item.get("type")), "type_code": _text(item.get("icao_type"), 6),
           "maker": _text(item.get("manufacturer")), "registration": _text(item.get("registration"), 12),
           "owner": _text(item.get("registered_owner")),
           "country": _text(item.get("registered_owner_country_name")),
           "photo": _text(item.get("url_photo_thumbnail"), 400)}
    return out if any(out.values()) else None


def read_photo(body):
    """{"src", "link", "by"} for the first photo planespotters lists, or None."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    photos = data.get("photos") if isinstance(data, dict) else None
    if not isinstance(photos, list):
        return None
    for photo in photos:
        if not isinstance(photo, dict):
            continue
        for key in ("thumbnail_large", "thumbnail"):
            thumb = photo.get(key)
            src = _text(thumb.get("src"), 400) if isinstance(thumb, dict) else ""
            if src.startswith("https://"):
                return {"src": src, "link": _text(photo.get("link"), 400), "by": _text(photo.get("photographer"))}
    return None


def route_words(route):
    """'LAX Los Angeles → JFK New York', or ''."""
    if not route:
        return ""

    def one(place):
        if not place:
            return "?"
        city = place.get("city") or place.get("name")
        return ("%s %s" % (place["code"], city)).strip() if place.get("code") else city

    return "%s → %s" % (one(route.get("origin")), one(route.get("destination")))


class Lookup:
    """What has been looked up, on disk under FOLDER, and the questions still out. get() never waits."""

    def __init__(self, folder=FOLDER, fetch=_fetch, clock=time.time, threads=True):
        self.folder, self.fetch, self.clock, self.threads = Path(folder), fetch, clock, threads
        self.known = {}             # key -> (when, value or None)
        self.asking = set()
        self.failed = {}            # key -> when the site could not be reached
        self._queue = []
        self._lock = threading.Lock()
        self._worker = None
        self._last = {}
        self.changed = 0            # grows with every answer, so a page knows to show it
        self._loaded = False

    # The disk
    def _path(self):
        return self.folder / "lookups.json"

    def _load(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            data = json.loads(self._path().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, item in data.items():
                    if isinstance(item, list) and len(item) == 2 and isinstance(item[0], (int, float)):
                        self.known[key] = (item[0], item[1])
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            now = self.clock()
            keep = {k: list(v) for k, v in self.known.items() if now - v[0] < AIRCRAFT_KEEP}
            tmp = self._path().with_suffix(".tmp")
            tmp.write_text(json.dumps(keep, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self._path())
        except OSError:
            pass

    # Asking
    def _fresh(self, key, keep):
        if self.clock() - self.failed.get(key, -1e18) < RETRY_SECONDS:
            return True
        item = self.known.get(key)
        if item is None:
            return False
        return self.clock() - item[0] < (keep if item[1] is not None else MISS_KEEP)

    def get(self, code, callsign=""):
        """(route or None, aircraft or None, photo or None) as known now. What is not known yet is asked for."""
        code = (code or "").lower()
        callsign = re.sub(r"\s+", "", (callsign or "").upper())
        with self._lock:
            self._load()
            wanted = []
            if _HEX.match(code):
                for key, keep in (("aircraft:" + code, AIRCRAFT_KEEP), ("photo:" + code, AIRCRAFT_KEEP)):
                    if not self._fresh(key, keep):
                        wanted.append(key)
            if _CALLSIGN.match(callsign) and not callsign.isdigit():
                if not self._fresh("route:" + callsign, ROUTE_KEEP):
                    wanted.append("route:" + callsign)
            for key in wanted:
                if key not in self.asking:
                    self.asking.add(key)
                    self._queue.append(key)
            if self._queue and self.threads and (self._worker is None or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._work, daemon=True, name="aircraft-lookup")
                self._worker.start()

            def value(key):
                item = self.known.get(key)
                return item[1] if item else None
            photo = value("photo:" + code)
            if photo and photo.get("file") and not Path(photo["file"]).is_file():
                photo = None
            return value("route:" + callsign) if callsign else None, value("aircraft:" + code), photo

    def _work(self):
        while True:
            with self._lock:
                if not self._queue:
                    return
                key = self._queue.pop(0)
            try:
                value, reached = self.answer(key), True
            except (OSError, ValueError):
                value, reached = None, False
            except Exception:
                value, reached = None, False
            with self._lock:
                self.asking.discard(key)
                if reached:
                    self.known[key] = (self.clock(), value)
                    self.failed.pop(key, None)
                    self._save()
                else:
                    self.failed[key] = self.clock()
                self.changed += 1

    def _pace(self, site):
        wait = GAP_SECONDS - (time.monotonic() - self._last.get(site, -1e9))
        if wait > 0 and self.threads:
            time.sleep(wait)
        self._last[site] = time.monotonic()

    def answer(self, key):
        """Ask the site for one key. None when it does not know; OSError when it cannot be reached."""
        kind, _, what = key.partition(":")
        if kind in ("route", "aircraft", "photo"):
            if kind == "route":
                self._pace("adsbdb")
                status, body = self.fetch(ROUTE_URL % urllib.parse.quote(what))
                return read_route(body) if status == 200 else None
            if kind == "aircraft":
                self._pace("adsbdb")
                status, body = self.fetch(AIRCRAFT_URL % what)
                return read_aircraft(body) if status == 200 else None
            if kind == "photo":
                self._pace("planespotters")
                status, body = self.fetch(PHOTO_URL % what)
                photo = read_photo(body) if status == 200 else None
                if photo is None:
                    return None
                status, image = self.fetch(photo["src"], MAX_PHOTO)
                if status != 200 or not image or len(image) > MAX_PHOTO or image[:3] != b"\xff\xd8\xff":
                    return None
                self.folder.mkdir(parents=True, exist_ok=True)
                path = self.folder / ("%s.jpg" % what)
                path.write_bytes(image)
                return dict(photo, file=str(path))
        return None


LOOKUP = Lookup()
