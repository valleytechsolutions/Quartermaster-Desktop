"""The Stats page: each site is read with the user's own keys, answers are kept, and Wardrift signs in once."""

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from quartermaster import accounts

from qmdesk import stats, statspage

WIGLE = {"success": True, "user": "blackbeard", "rank": 1520, "monthRank": 88,
         "statistics": {"discoveredWiFiGPS": 48211, "discoveredWiFi": 49002, "discoveredBtGPS": 9120,
                        "discoveredCellGPS": 311, "eventMonthCount": 14, "eventPrevMonthCount": 22,
                        "totalWiFiLocations": 402113, "first": "2021-04-02 10:11:12", "rank": 1520}}
WDGWARS = {"username": "anne", "wifi": 30500, "ble": 7400, "aircraft": 1210, "mesh": 64, "total": 39174,
           "badges": [{"id": 1}, {"id": 2}, {"id": 3}], "gang": {"name": "Night Owls", "tag": "OWL"},
           "new_ap_limit": {"used": 812, "limit": 5000}}
DASHBOARD = {"characters": [{"name": "Calico", "level": 17, "currency": 2290, "exp_to_next_level": 640,
                             "faction_id": 3, "class_name": "Ranger"}],
             "wardrive": {"lifetime": {"access_points_discovered": 41077, "routes_logged": 96, "threats_flagged": 12},
                          "streak_days": 5}}


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    from qmdesk import theme
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.STYLE)
    return a


class Site(BaseHTTPRequestHandler):
    seen = []
    token = "tok-123"
    password = "s3cret"

    def log_message(self, *args):
        pass

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Site.seen.append(("GET", self.path, dict(self.headers)))
        if self.path == "/api/v2/stats/user":
            ok = self.headers.get("Authorization") == "Basic " + accounts.wigle_basic(
                {"wigle_name": "AIDabcdef12", "wigle_token": "tokentoken99"})
            return self._send(200, WIGLE) if ok else self._send(401, {"success": False})
        if self.path == "/api/me":
            return self._send(200, WDGWARS) if self.headers.get("X-API-Key") == "k" * 64 else self._send(401, {})
        if self.path == "/v1/dashboard":
            good = self.headers.get("Authorization") == "Bearer " + Site.token
            # A real dashboard is long: routes, items and history run far past 64 KiB.
            big = dict(DASHBOARD, recent_routes=[{"id": i, "name": "route %d" % i, "points": [[1.0, 2.0]] * 20}
                                                 for i in range(400)])
            return self._send(200, big) if good else self._send(401, {"error": "unauthorized"})
        self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        Site.seen.append(("POST", self.path, body))
        if self.path == "/v1/auth/sign-in/username":
            if body.get("password") == Site.password:
                return self._send(200, {"session": {"token": Site.token, "expires_at": "2027-01-01T00:00:00Z"}})
            return self._send(401, {"error": "invalid credentials"})
        self._send(404, {})


@pytest.fixture
def site():
    Site.seen = []
    Site.token = "tok-123"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    yield {name: base for name in stats.SERVICES}
    server.shutdown()


@pytest.fixture
def keyfile(tmp_path):
    path = tmp_path / "accounts.json"
    accounts.save({"wigle_name": "AIDabcdef12", "wigle_token": "tokentoken99", "wdgwars_key": "k" * 64}, path)
    return path


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_reads_each_site_with_the_users_keys(site, keyfile, tmp_path):
    clock = Clock()
    s = stats.Stats(tmp_path / "stats.json", endpoints=site, clock=clock, accounts_path=keyfile)
    assert s.view("wardrift")["state"] == stats.SIGN_IN
    assert sorted(s.refresh(wait=True)) == ["wdgwars", "wigle"]

    w = s.view("wigle")
    assert w["state"] == stats.OK and w["numbers"]["wifi"] == 48211 and w["numbers"]["rank"] == 1520
    assert w["numbers"]["month_rank"] == 88 and w["numbers"]["first"] == "2021-04-02"
    d = s.view("wdgwars")
    assert d["numbers"]["total"] == 39174 and d["numbers"]["badges"] == 3
    assert d["numbers"]["gang"] == "Night Owls [OWL]" and d["numbers"]["new_cap"] == 5000
    # Wardrift is not asked without a sign-in: the upload key cannot read the dashboard.
    assert not [r for r in Site.seen if r[1] == "/v1/dashboard"]
    assert s.view("wardrift")["state"] == stats.SIGN_IN

    # The answers are kept in a file only the user can read, and shown again after a restart.
    path = tmp_path / "stats.json"
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = stats.Stats(path, endpoints=site, clock=clock, accounts_path=keyfile)
    assert again.view("wigle")["numbers"]["wifi"] == 48211
    assert "k" * 64 not in path.read_text()


def test_wardrift_signs_in_once_and_never_keeps_the_password(site, keyfile, tmp_path):
    clock = Clock()
    path = tmp_path / "stats.json"
    s = stats.Stats(path, endpoints=site, clock=clock, accounts_path=keyfile)
    done = threading.Event()
    answers = []
    s.sign_in("calico", "wrong", lambda a: (answers.append(a), done.set()))
    done.wait(10)
    assert answers[-1].state == stats.SIGN_IN and not s.signed_in()

    done.clear()
    s.sign_in("calico", Site.password, lambda a: (answers.append(a), done.set()))
    done.wait(10)
    assert answers[-1].state == stats.OK and s.signed_in() == "calico"
    for _ in range(100):
        if s.view("wardrift")["state"] == stats.OK and not s.busy():
            break
        threading.Event().wait(0.05)
    v = s.view("wardrift")
    assert v["numbers"]["networks"] == 41077 and v["numbers"]["faction"] == "Technocracy"
    assert v["numbers"]["level"] == 17 and v["numbers"]["streak"] == 5
    text = path.read_text()
    assert Site.password not in text and "tok-123" in text
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    # Wardrift ends the session: the page asks to sign in again and forgets the token.
    Site.token = "tok-456"
    clock.now += 2 * 3600
    s.refresh(manual=True, services=("wardrift",), wait=True)
    assert s.view("wardrift")["state"] == stats.SIGN_IN and not s.signed_in()
    assert "tok-123" not in path.read_text()


def test_refused_key_and_no_internet_are_said_plainly(site, tmp_path):
    keyfile = tmp_path / "accounts.json"
    accounts.save({"wdgwars_key": "x" * 64}, keyfile)
    s = stats.Stats(None, endpoints=dict(site, wigle="http://127.0.0.1:9"), accounts_path=keyfile)
    s.refresh(wait=True)
    assert s.view("wigle")["state"] == stats.NO_KEY          # no WiGLE key: WiGLE is not asked
    assert s.view("wdgwars")["state"] == stats.AUTH
    assert s.view("wdgwars")["numbers"] == {}
    accounts.save({"wigle_name": "AIDabcdef12", "wigle_token": "tokentoken99"}, keyfile)
    s.refresh(manual=True, wait=True)
    v = s.view("wigle")
    assert v["state"] in (stats.BUSY, stats.OFFLINE) and v["detail"]


def test_asks_each_site_only_as_often_as_it_allows(site, keyfile):
    clock = Clock()
    s = stats.Stats(None, endpoints=site, clock=clock, accounts_path=keyfile)
    assert set(s.refresh(wait=True)) == {"wigle", "wdgwars"}
    assert s.refresh(wait=True) == []                        # just asked
    clock.now += 30
    assert s.refresh(manual=True, wait=True) == []           # Refresh waits a minute between two looks
    clock.now += stats.EVERY["wdgwars"]
    assert s.refresh(wait=True) == ["wdgwars"]               # WiGLE keeps a longer gap
    clock.now += stats.EVERY["wigle"]
    assert "wigle" in s.refresh(wait=True)


def test_growth_keeps_a_point_a_day(site, keyfile):
    clock = Clock()
    s = stats.Stats(None, endpoints=site, clock=clock, accounts_path=keyfile)
    for day, value in enumerate((40000, 41000, 43500, 46000, 48211)):
        WIGLE["statistics"]["discoveredWiFiGPS"] = value
        clock.now = 1_800_000_000.0 + day * 86400
        s.refresh(manual=True, services=("wigle",), wait=True)
        clock.now += 3600
        s.refresh(manual=True, services=("wigle",), wait=True)  # a second look the same day replaces the point
    v = s.view("wigle")
    assert len(v["history"]) == 5
    gain, span = v["growth"]
    assert gain == 8211 and span >= 4 * 86400
    WIGLE["statistics"]["discoveredWiFiGPS"] = 48211


def test_odd_answers_never_break_the_page():
    assert stats.read_wigle({"statistics": "nope", "rank": "12"})["rank"] == 12
    assert stats.read_wdgwars({"user": {"username": "x", "wifi": 2, "ble": True}})["total"] == 2
    assert stats.read_wardrift({"characters": ["?"], "wardrive": []})["networks"] is None
    assert stats.growth([[0, 1]], 10) is None


def test_stats_page_shows_numbers_and_sign_in(app, site, keyfile, tmp_path):
    from quartermaster import config
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow

    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "data", demo=True)
    ctl.stats = stats.Stats(None, endpoints=site, accounts_path=keyfile)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    w.open_page("Stats")
    page = w.pages["Stats"]
    for _ in range(200):
        if not ctl.stats.busy():
            break
        threading.Event().wait(0.02)
    page.refresh(ask=False)
    app.processEvents()
    card = page.cards["wigle"]
    assert card.value.text() == "48,211" and card.chip.text() == "● Live"
    assert page.cards["wdgwars"].value.text() == "39,174"
    wardrift = page.cards["wardrift"]
    assert wardrift.body.currentIndex() == 1 and wardrift.password.isVisibleTo(w)
    assert wardrift.password.echoMode() == wardrift.password.EchoMode.Password
    # Everything fits the 8-inch screen: no card is cut off at 960 x 600.
    for c in page.cards.values():
        assert c.geometry().bottom() <= page.height() and c.width() >= 214
    assert page.profile.name.text() in ("blackbeard", "anne")
    assert [p.text for p in card.pills if p.isVisibleTo(w)] == ["World #1,520", "Month #88"]
    assert "48,211" in statspage.as_text(ctl.stats.view("wigle"))
    page.share()
    assert page.last_share is not None and page.last_share.exists()
    ctl.close()


def test_site_icons_come_from_the_site_and_are_kept(tmp_path):
    from qmdesk import siteart
    html = ('<html><head><link rel="icon" href="/fav.png" sizes="32x32">'
            '<link rel="apple-touch-icon" sizes="180x180" href="https://cdn.example/touch.png">'
            '<link rel="mask-icon" href="/mask.svg"></head></html>')
    links = siteart.icon_links(html, "https://wigle.net/")
    assert links == ["https://cdn.example/touch.png", "https://wigle.net/fav.png", "https://wigle.net/favicon.ico"]
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    asked = []

    def fetch(url):
        asked.append(url)
        return {"https://wigle.net/": html.encode(), "https://cdn.example/touch.png": b"<html>nope</html>",
                "https://wigle.net/fav.png": png}.get(url, b"")
    art = siteart.Art(tmp_path, fetch=fetch, built_in=tmp_path / "none")
    done = threading.Event()
    art.on_change = done.set
    assert art.logo("wigle") is None            # not there yet: the page shows letters meanwhile
    assert done.wait(5)
    path = art.logo("wigle")
    assert path.read_bytes() == png             # the web page that was not a picture was passed over
    assert asked[:3] == ["https://wigle.net/", "https://cdn.example/touch.png", "https://wigle.net/fav.png"]
    asked.clear()
    assert art.logo("wigle") == path and asked == []     # kept: not fetched again
    assert art.avatar("https://nowhere.example/a.png") is None


def test_wardrift_character_is_read_with_its_picture_and_stats():
    hero = {"id": 7, "name": "Calico Jack", "level": 17, "class_name": "Ranger", "faction_id": 3, "exp": 360,
            "exp_to_next_level": 640, "sprite": "/img/classes/ranger.png", "user_id": 4,
            "attributes": {"stealth": 12, "luck": 4}, "title": "Sea Dog", "created_at": "2024-01-01"}
    n = stats.read_wardrift({"characters": [hero, {"name": "Alt"}], "wardrive": {}})
    assert n["hero_art"] == "https://wardrift.net/img/classes/ranger.png"
    assert n["heroes"] == 2
    names = [name for name, _ in n["character"]]
    assert ("Stealth", "12") in n["character"] and ("Title", "Sea Dog") in n["character"]
    assert not any("id" in x.lower() or "created" in x.lower() for x in names)
    lines = statspage.hero_lines(json.loads(json.dumps(n)))        # as kept on disk
    assert lines[0] == ("Level", "17") and ("Characters", "2") in lines and ("Luck", "4") in lines
    assert statspage.initials("Calico Jack") == "CJ"


def test_character_card_opens_from_the_wardrift_card(app, tmp_path):
    n = stats.read_wardrift(DASHBOARD)
    card = statspage.CharacterCard(n, None)
    assert card.lines[0] == ("Level", "17") and card.picture.letters == "Ca"
    card.close()


def test_site_logo_from_manifest_or_your_own_file(tmp_path):
    from qmdesk import siteart
    html = '<link rel="manifest" href="/site.webmanifest"><link rel="icon" href="/fav.png">'
    manifest = json.dumps({"icons": [{"src": "/i/192.png", "sizes": "192x192"},
                                     {"src": "/i/512.png", "sizes": "512x512"}]})
    png = b"\x89PNG\r\n\x1a\n" + b"1" * 64
    asked = []

    def fetch(url):
        asked.append(url)
        return {"https://wdgwars.pl/": html.encode(), "https://wdgwars.pl/site.webmanifest": manifest.encode(),
                "https://wdgwars.pl/i/512.png": png}.get(url, b"")
    art = siteart.Art(tmp_path / "cache", fetch=fetch, own=tmp_path / "logos", built_in=tmp_path / "none")
    done = threading.Event()
    art.on_change = done.set
    assert art.logo("wdgwars") is None and done.wait(5)
    assert art.logo("wdgwars").read_bytes() == png and asked[2] == "https://wdgwars.pl/i/512.png"
    (tmp_path / "logos").mkdir()
    mine = tmp_path / "logos" / "wdgwars.svg"
    mine.write_text("<svg/>")
    assert art.logo("wdgwars") == mine


def test_wardrift_logo_comes_from_the_app_not_a_stock_favicon(tmp_path):
    from qmdesk import siteart
    shell = '<html><head><link rel="icon" href="/vite.svg"><script type="module" src="/assets/index-Q1.js"></script>'
    script = 'a="/assets/logo-9fA2.svg";b="/assets/meshtastic-logo.png";c=`/assets/bg.png`'
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>'
    stock = b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>'

    def fetch(url):
        return {"https://wardrift.net/": shell.encode(), "https://wardrift.net/assets/index-Q1.js": script.encode(),
                "https://wardrift.net/assets/logo-9fA2.svg": svg, "https://wardrift.net/vite.svg": stock,
                }.get(url, shell.encode())          # a web app answers its own page for any path
    art = siteart.Art(tmp_path / "cache", fetch=fetch, own=False, built_in=tmp_path / "none")
    done = threading.Event()
    art.on_change = done.set
    assert art.logo("wardrift") is None and done.wait(5)
    assert art.logo("wardrift").read_bytes() == svg


def test_a_logo_you_choose_is_kept_and_can_be_undone(tmp_path):
    from qmdesk import siteart
    pic = tmp_path / "mine.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"2" * 64)
    folder = tmp_path / "logos"
    saved = siteart.set_own_logo("wardrift", pic, folder)
    assert saved == folder / "wardrift.png" and siteart.own_logo("wardrift", folder) == saved
    (tmp_path / "notes.txt").write_text("hello")
    with pytest.raises(ValueError):
        siteart.set_own_logo("wardrift", tmp_path / "notes.txt", folder)
    assert siteart.own_logo("wardrift", folder) == saved          # a bad pick keeps the one you had
    siteart.set_own_logo("wardrift", None, folder)
    assert siteart.own_logo("wardrift", folder) is None


def test_a_shipped_logo_beats_the_site_and_yours_beats_both(tmp_path):
    from qmdesk import siteart
    shipped, mine = tmp_path / "shipped", tmp_path / "mine"
    shipped.mkdir()
    (shipped / "wardrift.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"3" * 64)
    asked = []
    art = siteart.Art(tmp_path / "cache", fetch=lambda url: asked.append(url) or b"", own=mine, built_in=shipped)
    assert art.logo("wardrift") == shipped / "wardrift.png" and asked == []      # nothing fetched
    siteart.set_own_logo("wardrift", shipped / "wardrift.png", mine)
    assert art.logo("wardrift") == mine / "wardrift.png"


def test_the_app_ships_the_wardrift_logo():
    from qmdesk import siteart
    path = siteart.built_in_logo("wardrift")
    assert path is not None and siteart.looks_like_picture(path.read_bytes())
