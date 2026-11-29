"""Your own standing on WiGLE, WDGWars and Wardrift: what each site counts for your account, and how it grows.

WiGLE and WDGWars answer with the same keys the uploads use. Wardrift's upload key cannot read your dashboard, so
Wardrift asks for one sign-in with your account. Only the session it gives back is kept, never the password, and
when Wardrift ends that session the page asks you to sign in again.

Every answer is kept with the time it came, so the page shows the last numbers with no internet, and a point a day
of each site's main number draws its growth. No Qt here: the page reads Stats.view() and calls refresh().
"""

import http.client
import json
import os
from pathlib import Path
import ssl
import threading
import time
import urllib.parse

from quartermaster import accounts as keys, uploads

from . import __version__

PATH = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "quartermaster-desktop" / "stats.json"
ENDPOINTS = {"wigle": "https://api.wigle.net", "wdgwars": "https://wdgwars.pl", "wardrift": "https://wardrift.net"}
SITES = {"wigle": "https://wigle.net/stats", "wdgwars": "https://wdgwars.pl", "wardrift": "https://wardrift.net"}
SERVICES = ("wigle", "wdgwars", "wardrift")
NAMES = keys.SERVICE_NAMES
AGENT = "Quartermaster-Desktop/%s" % __version__

# How often each site is asked by itself while the page is open. WiGLE keeps a tight daily allowance for its API.
EVERY = {"wigle": 3 * 3600, "wdgwars": 30 * 60, "wardrift": 30 * 60}
# Refresh pressed by hand still waits this long between two questions to the same site.
MIN_GAP = 60
HISTORY_DAYS = 400
WEEK = 7 * 86400

OK, NO_KEY, SIGN_IN, AUTH, BUSY, OFFLINE, ERROR = "ok", "nokey", "signin", "auth", "busy", "offline", "error"

FACTIONS = {1: "Arcanum", 2: "Crusade", 3: "Technocracy"}


class Answer:
    """What one question to a site gave: a state, a line for people, and the numbers when it worked."""

    __slots__ = ("state", "detail", "data", "retry_after", "raw")

    def __init__(self, state, detail="", data=None, retry_after=0, raw=None):
        self.state, self.detail, self.data, self.retry_after = state, str(detail)[:160], data, retry_after
        self.raw = raw

    def __repr__(self):
        return "Answer(%r, %r)" % (self.state, self.detail)


# Reading the answers. Sites add and rename fields, so every value is checked and anything odd is left out.

def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _first(data, *names):
    for name in names:
        value = _number(data.get(name)) if isinstance(data, dict) else None
        if value is not None:
            return value
    return None


def _text(value, limit=40):
    if isinstance(value, str) and value.strip():
        return "".join(ch for ch in value.strip() if ch.isprintable())[:limit]
    return ""


def _day(value):
    """'2019-05-04 ...' or a time stamp, as 2019-05-04."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return time.strftime("%Y-%m-%d", time.localtime(value / 1000 if value > 1e11 else value))
    text = _text(value, 64)
    return text[:10] if len(text) >= 10 and text[4] == "-" and text[7] == "-" else ""


PICTURE_KEYS = ("avatar_url", "avatar", "avatarUrl", "picture", "image_url", "image", "imageUrl", "portrait_url",
                "portrait", "photo", "profile_image")
ART_KEYS = PICTURE_KEYS + ("sprite_url", "sprite", "spriteUrl", "art_url", "art", "artwork", "model_image",
                           "character_image", "class_image", "icon_url", "icon", "thumbnail", "thumb")


def _url(*sources, keys=PICTURE_KEYS, base=""):
    """A picture's address from the first source that names one over https. With a base, a site path such as
    /img/ranger.png is read on that site."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if isinstance(value, dict):
                value = value.get("url") or value.get("src") or value.get("href")
            if not isinstance(value, str) or len(value) >= 600:
                continue
            if base and value.startswith("/") and not value.startswith("//"):
                value = base.rstrip("/") + value
            if value.startswith("https://"):
                return value
    return ""


HIDDEN = {"id", "ids", "uuid", "user", "owner", "token", "key", "secret", "url", "image", "sprite", "avatar", "icon",
          "created", "updated", "deleted", "art", "thumb", "thumbnail", "portrait", "picture", "photo", "email",
          "password", "ip", "at", "imageurl", "avatarurl", "userid"}


def _hidden(key):
    words = [w for w in key.lower().replace("-", "_").split("_") if w]
    return not words or any(w in HIDDEN for w in words) or key.endswith(("Id", "ID", "Url", "URL"))


def character(hero):
    """Everything a character says about itself that a person would read: (name, value) pairs, nested stats
    included, ids and links left out."""
    out = []

    def walk(data, prefix, depth):
        for key, value in list(data.items())[:80]:
            k = str(key)
            if _hidden(k) or k in ("name", "class_name", "faction", "faction_id", "level",
                                                             "exp", "exp_to_next_level", "currency"):
                continue
            label = (prefix + " " if prefix else "") + k.replace("_", " ").strip().capitalize()
            if isinstance(value, bool):
                out.append((label[:32], "Yes" if value else "No"))
            elif isinstance(value, (int, float)):
                out.append((label[:32], "{:,}".format(value) if isinstance(value, int) else "%.4g" % value))
            elif isinstance(value, str) and _text(value) and not value.startswith(("http", "/")):
                out.append((label[:32], _text(value)))
            elif isinstance(value, dict) and depth < 2:
                walk(value, k.replace("_", " ").capitalize() if depth else "", depth + 1)
    if isinstance(hero, dict):
        walk(hero, "", 0)
    return out[:24]


def shape(data, depth=0):
    """The layout of an answer with no values in it: names and kinds only, safe to copy into a bug report."""
    if depth > 4:
        return "…"
    if isinstance(data, dict):
        return {str(k)[:40]: shape(v, depth + 1) for k, v in list(data.items())[:60]}
    if isinstance(data, list):
        return [shape(data[0], depth + 1), "×%d" % len(data)] if data else []
    return type(data).__name__


def read_wigle(data):
    stats = data.get("statistics") if isinstance(data.get("statistics"), dict) else {}
    both = dict(stats, **{k: v for k, v in data.items() if k != "statistics"})
    return {
        "user": _text(data.get("user") or data.get("userName") or stats.get("userName")),
        "wifi": _first(stats, "discoveredWiFiGPS", "discoveredWiFi"),
        "wifi_all": _first(stats, "discoveredWiFi"),
        "bluetooth": _first(stats, "discoveredBtGPS", "discoveredBt"),
        "cell": _first(stats, "discoveredCellGPS", "discoveredCell"),
        "locations": _first(stats, "totalWiFiLocations"),
        "month": _first(stats, "eventMonthCount"),
        "last_month": _first(stats, "eventPrevMonthCount"),
        "rank": _first(both, "rank"),
        "month_rank": _first(both, "monthRank"),
        "prev_rank": _first(both, "prevRank"),
        "prev_month_rank": _first(both, "prevMonthRank"),
        "first": _day(stats.get("first")),
        "last": _day(stats.get("last")),
    }


def _gang(value):
    if isinstance(value, dict):
        name = _text(value.get("name") or value.get("tag"))
        tag = _text(value.get("tag"), 8)
        return "%s [%s]" % (name, tag) if name and tag and tag != name else name
    return _text(value)


def read_wdgwars(data):
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    both = dict(user, **data)
    badges = both.get("badges")
    limit = both.get("new_ap_limit")
    used = cap = None
    if isinstance(limit, dict):
        used = _first(limit, "used", "count", "today")
        cap = _first(limit, "limit", "max", "cap")
    wifi, ble = _first(both, "wifi", "wifi_count"), _first(both, "ble", "bluetooth", "ble_count")
    aircraft, mesh = _first(both, "aircraft", "aircraft_count"), _first(both, "mesh", "meshcore", "mesh_count")
    total = _first(both, "total", "total_count")
    if total is None and any(v is not None for v in (wifi, ble, aircraft, mesh)):
        total = sum(v or 0 for v in (wifi, ble, aircraft, mesh))
    return {
        "user": _text(both.get("username") or both.get("name")),
        "total": total, "wifi": wifi, "ble": ble, "aircraft": aircraft, "mesh": mesh,
        "badges": len(badges) if isinstance(badges, list) else _number(badges),
        "gang": _gang(both.get("gang") or both.get("team")),
        "rank": _first(both, "rank", "position", "global_rank"),
        "level": _first(both, "level"),
        "new_used": used, "new_cap": cap,
        "avatar": _url(both, user),
        "since": _day(both.get("created_at") or both.get("joined") or both.get("member_since")),
    }


def _unwrap(data, *wanted):
    """Some answers hold the useful part one level down, under data or similar."""
    if any(k in data for k in wanted):
        return data
    for key in ("data", "dashboard", "result", "user", "profile"):
        inner = data.get(key)
        if isinstance(inner, dict) and any(k in inner for k in wanted):
            return inner
    return data


def read_wardrift(data):
    data = _unwrap(data, "characters", "wardrive")
    people = data.get("characters") if isinstance(data.get("characters"), list) else []
    hero = next((c for c in people if isinstance(c, dict)), {})
    drive = data.get("wardrive") if isinstance(data.get("wardrive"), dict) else {}
    life = drive.get("lifetime") if isinstance(drive.get("lifetime"), dict) else {}
    faction = hero.get("faction")
    if not _text(faction):
        code = _number(hero.get("faction_id") if hero.get("faction_id") is not None else faction)
        faction = FACTIONS.get(code, "") if code is not None else ""
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    return {
        "user": _text(user.get("username") or data.get("username")),
        "hero": _text(hero.get("name")),
        "class": _text(hero.get("class_name")),
        "faction": _text(faction),
        "level": _first(hero, "level"),
        "coin": _first(hero, "currency"),
        "to_next": _first(hero, "exp_to_next_level"),
        "networks": _first(life, "access_points_discovered"),
        "routes": _first(life, "routes_logged"),
        "threats": _first(life, "threats_flagged"),
        "streak": _first(drive, "streak_days"),
        "exp": _first(hero, "exp", "experience", "xp", "current_exp"),
        "avatar": _url(user, data) or _url(hero),
        "hero_art": _url(hero, keys=ART_KEYS, base=ENDPOINTS["wardrift"]),
        "heroes": len([c for c in people if isinstance(c, dict)]),
        "character": character(hero),
        "since": _day(user.get("created_at") or data.get("created_at")),
    }


HEADLINE = {"wigle": "wifi", "wdgwars": "total", "wardrift": "networks"}


# Asking the sites

MAX_REPLY = 8 * 1024 * 1024


def _request(method, url, headers, body=None, timeout=30, agent=AGENT):
    """Like the uploader's request, but reads the whole answer: a dashboard runs far past the 64 KiB an upload reply
    needs, and a cut answer is not JSON at all."""
    target = urllib.parse.urlsplit(url)
    if target.scheme == "https":
        conn = http.client.HTTPSConnection(target.hostname, target.port or 443, timeout=timeout,
                                           context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=timeout)
    try:
        conn.putrequest(method, target.path + ("?" + target.query if target.query else "") or "/",
                        skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.putheader("User-Agent", agent)
        conn.putheader("Accept", "application/json")
        conn.putheader("Connection", "close")
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        if body is not None:
            conn.send(body)
        response = conn.getresponse()
        return response.status, response.read(MAX_REPLY)
    finally:
        conn.close()


def _ask(method, url, headers, body=None, timeout=30, picky=False):
    """picky: a site whose front door turns away what does not look like a browser (Wardrift's does on some
    routes). A refusal that is a web page rather than an answer is then asked once more as a browser."""
    status, reply = _request(method, url, headers, body, timeout=timeout)
    data = _decode(reply)
    if picky and status == 403 and data is None:
        status, reply = _request(method, url, headers, body, timeout=timeout, agent=uploads.BROWSER_AGENT)
        data = _decode(reply)
    return status, data


def _decode(reply):
    try:
        return json.loads(reply.decode("utf-8", "replace"))
    except ValueError:
        return None


def _refused(site, status, data):
    reason = uploads._reason(data) if isinstance(data, dict) else ""
    if status in (401, 403):
        return Answer(AUTH, "%s did not accept the key" % site)
    if status == 429:
        return Answer(BUSY, "%s asks to wait before the next look" % site, retry_after=15 * 60)
    if status >= 500 or status in (408, 425):
        return Answer(BUSY, "%s is busy (%d). Will try again" % (site, status), retry_after=5 * 60)
    return Answer(ERROR, "%s answered %d%s" % (site, status, ": " + reason if reason else ""))


def _guarded(call):
    outcome = uploads._guarded(call)
    if isinstance(outcome, Answer):
        return outcome
    # uploads._guarded turns a network failure into an upload Outcome: say the same thing here.
    text = outcome.detail
    return Answer(OFFLINE if "internet" in text.lower() else BUSY, text.replace(". Will try again", ""),
                  retry_after=5 * 60)


def fetch_wigle(accounts, base=ENDPOINTS["wigle"], session=None):
    if not keys.configured(accounts, "wigle"):
        return Answer(NO_KEY, "Add your WiGLE API name and token in Settings > API Keys")

    def call():
        status, data = _ask("GET", base + "/api/v2/stats/user",
                            {"Authorization": "Basic " + keys.wigle_basic(accounts)})
        if status == 200 and isinstance(data, dict) and data.get("success") is not False:
            return Answer(OK, "", read_wigle(data), raw=shape(data))
        if status == 200:
            return Answer(AUTH, "WiGLE did not accept the name and token")
        return _refused("WiGLE", status, data)
    return _guarded(call)


def fetch_wdgwars(accounts, base=ENDPOINTS["wdgwars"], session=None):
    if not keys.configured(accounts, "wdgwars"):
        return Answer(NO_KEY, "Add your WDGWars API key in Settings > API Keys")

    def call():
        status, data = _ask("GET", base + "/api/me", {"X-API-Key": accounts["wdgwars_key"]})
        if status == 200 and isinstance(data, dict):
            return Answer(OK, "", read_wdgwars(data), raw=shape(data))
        if status == 200:
            return Answer(ERROR, "WDGWars sent an answer this version cannot read")
        return _refused("WDGWars", status, data)
    return _guarded(call)


def fetch_wardrift(accounts, base=ENDPOINTS["wardrift"], session=None):
    token = (session or {}).get("token", "")
    if not token:
        return Answer(SIGN_IN, "Sign in to Wardrift once to see your stats")

    def call():
        status, data = _ask("GET", base + "/v1/dashboard", {"Authorization": "Bearer " + token}, picky=True)
        if status == 200 and isinstance(data, dict):
            return Answer(OK, "", read_wardrift(data), raw=shape(data))
        if status == 200:
            return Answer(ERROR, "Wardrift sent an answer this version cannot read")
        if status in (401, 403):
            return Answer(SIGN_IN, "Wardrift ended the sign-in. Sign in again")
        return _refused("Wardrift", status, data)
    return _guarded(call)


def sign_in_wardrift(username, password, base=ENDPOINTS["wardrift"]):
    """Returns (Answer, session). The password goes to Wardrift alone and is not kept anywhere."""
    username = str(username or "").strip()[:80]
    if not username or not password:
        return Answer(SIGN_IN, "Type your Wardrift username and password"), None
    body = json.dumps({"username": username, "password": str(password), "remember_me": True}).encode("utf-8")
    holder = {}

    def call():
        status, data = _ask("POST", base + "/v1/auth/sign-in/username", {"Content-Type": "application/json"}, body,
                            picky=True)
        found = data.get("session") if isinstance(data, dict) else None
        token = found.get("token") if isinstance(found, dict) else None
        if status == 200 and isinstance(token, str) and token:
            holder["session"] = {"token": token[:4096], "expires": _text(found.get("expires_at"), 40),
                                 "username": username}
            return Answer(OK, "Signed in to Wardrift as %s" % username)
        if status in (400, 401, 403, 422):
            return Answer(SIGN_IN, "Wardrift did not accept that username and password")
        if status == 200:
            return Answer(ERROR, "Wardrift signed in but sent no session")
        return _refused("Wardrift", status, data)
    answer = _guarded(call)
    return answer, holder.get("session")


FETCH = {"wigle": fetch_wigle, "wdgwars": fetch_wdgwars, "wardrift": fetch_wardrift}


# Keeping the answers

class Stats:
    """The last answer of each site, the growth of its main number, and the Wardrift session, in one file that only
    your user can read. path None keeps everything in memory (the tests and the screenshots)."""

    def __init__(self, path=PATH, endpoints=None, clock=time.time, accounts_path=None, fetch=None):
        self.path = Path(path) if path else None
        self.endpoints = dict(ENDPOINTS, **(endpoints or {}))
        self.clock = clock
        self.accounts_path = accounts_path
        self.fetch = dict(FETCH, **(fetch or {}))
        self._lock = threading.Lock()
        self._busy = set()
        self.on_change = lambda: None
        self.data = {"services": {}, "history": {}, "wardrift_session": {}}
        if self.path is not None:
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for key in self.data:
                        if isinstance(loaded.get(key), dict):
                            self.data[key] = loaded[key]
            except (OSError, ValueError):
                pass
        # Asked since the app started: a fresh start asks again, a saved answer is only shown meanwhile.
        self._asked = {}
        self.shapes = {}          # the layout of each site's last answer, kept in memory for bug reports
        self._stamp = keys.stamp(self.accounts_path)

    # The file
    def _save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_name("." + self.path.name)
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(self.data, out, indent=1)
                out.write("\n")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _accounts(self):
        return keys.load(self.accounts_path)

    # Asking
    def busy(self, service=None):
        with self._lock:
            return bool(self._busy) if service is None else service in self._busy

    def ready(self, service):
        """A key to ask with: the upload key, or for Wardrift a sign-in."""
        if service == "wardrift":
            return bool(self.signed_in())
        return keys.configured(self._accounts(), service)

    def due(self, service, manual=False):
        """Whether to ask this site now."""
        stamp = keys.stamp(self.accounts_path)
        if stamp != self._stamp:
            # New keys in Settings > API Keys: read with them right away.
            self._stamp = stamp
            self._asked = {k: v for k, v in self._asked.items() if k == "wardrift"}
            with self._lock:
                for name, entry in self.data["services"].items():
                    if name != "wardrift":
                        entry["wait_until"] = 0
        if not self.ready(service):
            return False
        with self._lock:
            if service in self._busy:
                return False
            entry = self.data["services"].get(service) or {}
        now = self.clock()
        asked = self._asked.get(service, 0)
        wait_until = entry.get("wait_until", 0)
        if now < wait_until and not (manual and now - asked >= 15 * 60):
            return False
        if manual:
            return now - asked >= MIN_GAP
        if not asked:
            # First look since the app started: ask unless the saved answer is newer than a few minutes.
            return now - entry.get("time", 0) >= min(EVERY[service], 10 * 60)
        return now - asked >= EVERY[service]

    def refresh(self, manual=False, services=SERVICES, wait=False):
        """Ask every site that is due, each on its own thread. Returns the sites asked."""
        started = [s for s in services if self.due(s, manual)]
        threads = []
        for service in started:
            with self._lock:
                self._busy.add(service)
            self._asked[service] = self.clock()
            t = threading.Thread(target=self._run, args=(service,), daemon=True, name="stats-" + service)
            t.start()
            threads.append(t)
        if started:
            self.on_change()
        if wait:
            for t in threads:
                t.join()
        return started

    def _run(self, service):
        try:
            answer = self.fetch[service](self._accounts(), self.endpoints[service],
                                         session=self.data.get("wardrift_session"))
        except Exception as exc:  # shown on the page, never raised in the window
            answer = Answer(ERROR, str(exc) or type(exc).__name__)
        self.record(service, answer)

    def record(self, service, answer):
        now = self.clock()
        with self._lock:
            self._busy.discard(service)
            entry = dict(self.data["services"].get(service) or {})
            entry.update(state=answer.state, detail=answer.detail, checked=now,
                         wait_until=now + answer.retry_after if answer.retry_after else 0)
            if answer.state == OK and isinstance(answer.data, dict):
                entry.update(numbers=answer.data, time=now)
                if answer.raw is not None:
                    self.shapes[service] = answer.raw
                self._grow(service, answer.data.get(HEADLINE[service]), now)
            elif answer.state in (NO_KEY, SIGN_IN, AUTH):
                # A key that is gone or refused shows nothing old as if it were current.
                if answer.state == SIGN_IN:
                    self.data["wardrift_session"] = {}
            self.data["services"][service] = entry
            self._save()
        self.on_change()

    def _grow(self, service, value, now):
        """One point a day of the main number: the newest of the day replaces the older one."""
        if value is None:
            return
        points = [p for p in self.data["history"].get(service, []) if isinstance(p, list) and len(p) == 2]
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if points and time.strftime("%Y-%m-%d", time.localtime(points[-1][0])) == day:
            points[-1] = [now, value]
        else:
            points.append([now, value])
        self.data["history"][service] = [p for p in points if now - p[0] <= HISTORY_DAYS * 86400]

    # Wardrift's sign-in
    def sign_in(self, username, password, done=lambda answer: None):
        def work():
            try:
                answer, session = sign_in_wardrift(username, password, self.endpoints["wardrift"])
            except Exception as exc:
                answer, session = Answer(ERROR, str(exc) or type(exc).__name__), None
            if session:
                with self._lock:
                    self.data["wardrift_session"] = session
                    self._save()
                self._asked.pop("wardrift", None)
                with self._lock:
                    entry = self.data["services"].get("wardrift")
                    if entry:
                        entry["wait_until"] = 0
                self.refresh(manual=True, services=("wardrift",))
            else:
                self.on_change()
            done(answer)
        threading.Thread(target=work, daemon=True, name="stats-signin").start()

    def sign_out(self):
        with self._lock:
            self.data["wardrift_session"] = {}
            self.data["services"].pop("wardrift", None)
            self.data["history"].pop("wardrift", None)
            self._save()
        self._asked.pop("wardrift", None)
        self.on_change()

    def signed_in(self):
        session = self.data.get("wardrift_session") or {}
        return session.get("username", "") if session.get("token") else ""

    # What the page shows
    def view(self, service):
        with self._lock:
            entry = dict(self.data["services"].get(service) or {})
            points = list(self.data["history"].get(service, []))
            busy = service in self._busy
        ready = self.ready(service)
        state = entry.get("state", "")
        if not ready:
            state = SIGN_IN if service == "wardrift" else NO_KEY
        numbers = entry.get("numbers") if ready and state not in (AUTH,) else None
        return {"service": service, "name": NAMES[service], "ready": ready, "busy": busy, "state": state,
                "detail": entry.get("detail", ""), "numbers": numbers or {}, "time": entry.get("time", 0),
                "checked": entry.get("checked", 0), "history": points if numbers else [],
                "growth": growth(points, self.clock()) if numbers else None, "site": SITES[service],
                "last_find": last_find(points) if numbers else 0}


def last_find(points):
    """When the main number last went up, from the daily points: 0 when it never moved."""
    points = sorted((p for p in points if isinstance(p, (list, tuple)) and len(p) == 2), key=lambda p: p[0])
    found = 0
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if v1 > v0:
            found = t1
    return found


def growth(points, now, span=WEEK):
    """How much the main number grew over the last week: (gain, seconds covered), or None with under a day of points."""
    points = sorted((p for p in points if isinstance(p, (list, tuple)) and len(p) == 2), key=lambda p: p[0])
    if len(points) < 2:
        return None
    newest = points[-1]
    start = next((p for p in points if now - p[0] <= span), points[0])
    if start is newest:
        start = points[-2]
    if newest[0] - start[0] < 3600:
        return None
    return newest[1] - start[1], newest[0] - start[0]


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return "%d min ago" % (seconds // 60)
    if seconds < 86400:
        return "%d h ago" % (seconds // 3600)
    days = seconds // 86400
    return "%d day%s ago" % (days, "" if days == 1 else "s")
