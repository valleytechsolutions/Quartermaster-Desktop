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
KEEP = 14 * 86400                # a picture is fetched again after two weeks
RETRY = 3600                     # a failed fetch waits an hour
MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF", b"\x00\x00\x01\x00", b"<svg", b"<?xml")
ICON_LINK = re.compile(r"<link\b[^>]*>", re.I)
OWN = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "quartermaster-desktop" / "logos"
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


class Art:
    """Files on disk for each site's icon and each profile picture. path() answers at once; fetching runs in the
    background and on_change is called when a new picture is ready."""

    def __init__(self, folder=CACHE, homes=None, fetch=None, clock=time.time, own=None):
        self.folder = Path(folder) if folder else None
        self.own = own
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
            return answer.read(MAX_BYTES + 1)

    def _file(self, key):
        return self.folder / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".img") if self.folder else None

    def path(self, key):
        """The file for a site's icon ("logo:wigle") or a picture's address, or None while there is none."""
        f = self._file(key)
        fresh = f is not None and f.exists() and self.clock() - f.stat().st_mtime < KEEP
        if not fresh:
            self._start(key)
        return f if f is not None and f.exists() else None

    def logo(self, service):
        if self.own is not False:
            mine = own_logo(service, self.own)
            if mine is not None:
                return mine
        return self.path("logo:" + service)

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
                home = self.homes[key[5:]]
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
