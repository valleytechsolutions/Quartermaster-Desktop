"""Pictures for the Stats page: each site's own icon and your profile picture, fetched once and kept on disk.

Nothing is shipped with the app: each site's logo is read from the site itself (the largest icon its home page or
its web manifest names, or its favicon), so it is always the site's current one. A picture you put in
~/.config/quartermaster-desktop/logos named after the site (wigle.png, wdgwars.svg, wardrift.png) wins over the
fetched one. Until a picture arrives, or when the computer is offline, the page draws a lettered badge in the site's
colour instead.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.parse
import urllib.request

from quartermaster import uploads

from . import stats

CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "quartermaster-desktop" / "art"
MAX_BYTES = 2 * 1024 * 1024
MAX_PAGE = 8 * 1024 * 1024       # a web app's script, read to find the logo it draws
# Sites whose page is a web app: the logo people know is drawn by the app's own script, and the favicon may be a
# stock one. For these the logo the script names comes first.
APP_LOGO = {"wardrift"}
SCRIPT_TAG = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
LOGO_PATH = re.compile(r"[\"'`(]([^\"'`()\s<>]{0,200}?logo[^\"'`()\s<>/]{0,80}?\.(?:svg|png|webp|jpe?g))[\"'`)?#]",
                       re.I)
KEEP = 14 * 86400                # a picture is fetched again after two weeks
RETRY = 3600                     # a failed fetch waits an hour
MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF", b"\x00\x00\x01\x00", b"<svg", b"<?xml")
ICON_LINK = re.compile(r"<link\b[^>]*>", re.I)
OWN = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "quartermaster-desktop" / "logos"
LOGO_VERSION = "#2"              # bumped when the way logos are found changes, so a stale one is fetched again
OWN_KINDS = (".png", ".svg", ".jpg", ".jpeg", ".webp", ".ico", ".gif")


def _attr(tag, name):
    m = re.search(r'\b%s\s*=\s*("([^"]*)"|\'([^\']*)\'|([^\s>]+))' % name, tag, re.I)
    return (m.group(2) or m.group(3) or m.group(4) or "") if m else ""


def icon_links(html, base):
    """The icons a home page names, best first: large touch icons, then any icon, then /favicon.ico."""
    found = []
    for tag in ICON_LINK.findall(html[:200000]):
        rel = _attr(tag, "rel").lower()
        href = _attr(tag, "href")
        if not href or "icon" not in rel or "mask" in rel:
            continue
        size = 0
        m = re.search(r"(\d+)x\d+", _attr(tag, "sizes"))
        if m:
            size = int(m.group(1))
        score = (2 if "apple-touch" in rel else 1, size, href.lower().endswith(".svg"))
        found.append((score, urllib.parse.urljoin(base, href)))
    links = [url for _, url in sorted(found, key=lambda f: f[0], reverse=True)]
    links.append(urllib.parse.urljoin(base, "/favicon.ico"))
    return _safe(links)


def _safe(links):
    return [u for u in dict.fromkeys(links) if u.startswith(("https://", "http://127.", "http://localhost"))]


def script_links(html, base):
    """The scripts a page loads from its own site, first ones first."""
    home = urllib.parse.urlsplit(base).netloc
    out = []
    for src in SCRIPT_TAG.findall(html[:200000]):
        url = urllib.parse.urljoin(base, src)
        if urllib.parse.urlsplit(url).netloc == home:
            out.append(url)
    return _safe(out)[:4]


def app_logos(script, base):
    """Logo pictures a web app's script names, the plainest names first ("logo.svg" before "logo-dark-small.png")."""
    found = []
    for path in LOGO_PATH.findall(script[:MAX_PAGE]):
        name = path.rsplit("/", 1)[-1].lower()
        if any(w in name for w in ("partner", "sponsor", "meshtastic", "wigle", "wdg", "github", "discord")):
            continue
        score = (name.startswith("logo"), name.endswith(".svg"), -len(name))
        found.append((score, urllib.parse.urljoin(base, path)))
    return _safe([url for _, url in sorted(found, key=lambda f: f[0], reverse=True)])[:6]


def manifest_link(html, base):
    for tag in ICON_LINK.findall(html[:200000]):
        if _attr(tag, "rel").lower() == "manifest" and _attr(tag, "href"):
            return urllib.parse.urljoin(base, _attr(tag, "href"))
    return ""


def manifest_icons(text, base):
    """The icons a web manifest lists, largest first: these are usually the sharpest copy of a site's logo."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    found = []
    for icon in (data.get("icons") if isinstance(data, dict) and isinstance(data.get("icons"), list) else [])[:40]:
        if not isinstance(icon, dict) or not isinstance(icon.get("src"), str):
            continue
        if "monochrome" in str(icon.get("purpose", "")):
            continue
        m = re.search(r"(\d+)x\d+", str(icon.get("sizes", "")))
        found.append((int(m.group(1)) if m else 0, urllib.parse.urljoin(base, icon["src"])))
    return _safe([url for _, url in sorted(found, key=lambda f: f[0], reverse=True)])


BUILT_IN = Path(__file__).resolve().parent / "assets" / "logos"


def built_in_logo(service, folder=None):
    """A logo that ships with the app, for a site whose own web page does not hand its logo out as a file."""
    return own_logo(service, folder or BUILT_IN)


def own_logo(service, folder=None):
    """A logo you put in the logos folder yourself, which always wins."""
    folder = Path(folder) if folder else OWN
    for kind in OWN_KINDS:
        f = folder / (service + kind)
        if f.is_file():
            return f
    return None


def looks_like_picture(data):
    head = data[:64].lstrip()
    return bool(data) and any(head.startswith(m) for m in MAGIC)


def set_own_logo(service, picture, folder=None):
    """Use a picture you chose as a site's logo: it is copied into the logos folder. None goes back to the site's."""
    folder = Path(folder) if folder else OWN
    data = kind = None
    if picture is not None:
        picture = Path(picture)
        kind = picture.suffix.lower() if picture.suffix.lower() in OWN_KINDS else ".png"
        data = picture.read_bytes()
        if not looks_like_picture(data) or len(data) > MAX_BYTES:
            raise ValueError("not a picture")
    for old in OWN_KINDS:
        try:
            (folder / (service + old)).unlink()
        except OSError:
            pass
    if picture is None:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (service + kind)
    target.write_bytes(data)
    return target


class Art:
    """Files on disk for each site's icon and each profile picture. path() answers at once; fetching runs in the
    background and on_change is called when a new picture is ready."""

    def __init__(self, folder=CACHE, homes=None, fetch=None, clock=time.time, own=None, built_in=None):
        self.folder = Path(folder) if folder else None
        self.own = own
        self.built_in = built_in
        self.homes = dict(stats.SITES, **(homes or {}))
        self.fetch = fetch or self._get
        self.clock = clock
        self.on_change = lambda: None
        self._lock = threading.Lock()
        self._busy = set()
        self._failed = {}

    @staticmethod
    def _get(url):
        """One picture or page, asked as a browser (some sites turn other callers away) and following redirects
        (a favicon often moves to a CDN)."""
        ask = urllib.request.Request(url, headers={"User-Agent": uploads.BROWSER_AGENT,
                                                   "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*,"
                                                             "text/html,application/json;q=0.9,*/*;q=0.8"})
        with urllib.request.urlopen(ask, timeout=20) as answer:
            if answer.status != 200 or not answer.geturl().startswith(("https://", "http://127.", "http://localhost")):
                return b""
            return answer.read(MAX_PAGE)

    def _file(self, key):
        return self.folder / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".img") if self.folder else None

    def path(self, key):
        """The file for a site's icon ("logo:wigle") or a picture's address, or None while there is none."""
        f = self._file(key)
        there = f is not None and f.exists()
        fresh = there and self.clock() - f.stat().st_mtime < KEEP
        if not fresh:
            self._start(key)
        # What was there before the fetch started: a fetch that ends at once must not change the answer mid-call.
        return f if there else None

    def logo(self, service):
        if self.own is not False:
            mine = own_logo(service, self.own)
            if mine is not None:
                return mine
        shipped = built_in_logo(service, self.built_in)
        if shipped is not None:
            return shipped
        return self.path("logo:" + service + LOGO_VERSION)

    def avatar(self, url):
        return self.path(url) if url else None

    def _start(self, key):
        if self.folder is None:
            return
        with self._lock:
            if key in self._busy or self.clock() - self._failed.get(key, 0) < RETRY:
                return
            self._busy.add(key)
        threading.Thread(target=self._run, args=(key,), daemon=True, name="stats-art").start()

    def _run(self, key):
        data = b""
        try:
            if key.startswith("logo:"):
                service = key[5:].split("#", 1)[0]
                home = self.homes[service]
                root = "%s://%s/" % urllib.parse.urlsplit(home)[:2]
                try:
                    page = self.fetch(root).decode("utf-8", "replace")
                except Exception:
                    page = ""
                links = icon_links(page, root)
                manifest = manifest_link(page, root)
                if manifest:
                    try:
                        listed = manifest_icons(self.fetch(manifest).decode("utf-8", "replace"), manifest)
                    except Exception:
                        listed = []
                    links = _safe(listed[:1] + links + listed[1:])
                if service in APP_LOGO:
                    drawn = []
                    for url in script_links(page, root):
                        try:
                            drawn += app_logos(self.fetch(url).decode("utf-8", "replace"), root)
                        except Exception:
                            pass
                    links = _safe(drawn + links)
                for url in links:
                    try:
                        data = self.fetch(url)
                    except Exception:
                        data = b""
                    if looks_like_picture(data) and len(data) <= MAX_BYTES:
                        break
                    data = b""
            else:
                data = self.fetch(key)
                if not looks_like_picture(data) or len(data) > MAX_BYTES:
                    data = b""
        except Exception:
            data = b""
        with self._lock:
            self._busy.discard(key)
            if not data:
                self._failed[key] = self.clock()
        if data:
            f = self._file(key)
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_name("." + f.name)
                tmp.write_bytes(data)
                os.replace(tmp, f)
            except OSError:
                return
            self.on_change()
