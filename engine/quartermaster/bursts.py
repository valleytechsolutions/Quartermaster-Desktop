"""Wi-Fi scanning in short bursts, with every radio drawing its channels from one pool.

A sweep of all three bands takes an adapter 10 to 15 seconds, and a car passes an access point in less. So a radio
scans a few channels at a time, half a second or so, and each burst takes the channels that are most overdue and that
no other radio is on (radio/channel_conductor.py). The busy channels come round every second or two, the rare ones
in between, and 6 GHz right away when a 2.4 or 5 GHz beacon says there is an access point there.

A burst is started over nl80211: by the radio helper, which holds the one privilege it needs, or directly when the app
runs as root. Linux says when it is over and what was heard, with no `iw` process for either. Where neither works the
fleet scans as it did before (wifi.AdapterScanner)."""

import errno
import os
import socket
import threading
import time

from . import wifi
from .radio import nl80211
from .radio.channel_conductor import Conductor, band

REREAD = 20.0              # seconds: the channels Linux allows are looked up again this often
ONLINE_DUTY = 0.6          # the share of the time a radio that carries the network connection scans
SPARED_DUTY = 0.3          # ... and while standing still with another radio free to do the work
MOVING = 3.0               # metres a second: from here on a link that is slow for a moment matters less than the street
EARSHOT = 90.0             # metres of road along which a usual access point is heard
PACE_EVERY = 2.0           # seconds between looks at the speed
LONGEST_WAIT = 15.0        # seconds for a scan to end
RECONNECT = 20.0           # seconds a radio that lost its connection is left alone to find it again
GRACE = 0.15               # seconds: results are read from a little before the burst began
FOREIGN_WAIT = 6.0         # seconds: another program's scan is waited for this long
MAX_SEEN = 400000
SYS_NET = "/sys/class/net"
WORLD = ("", "00", "99")
WORDS = {errno.ENETDOWN: "is switched off (down)", errno.ENODEV: "is gone", 132: "is blocked by rfkill (airplane mode)"}


class Unsupported(OSError):
    """Bursts do not work here: scan the old way."""


class HelperStart:
    """Starts bursts through the radio helper."""

    def __init__(self, client, burst=True):
        self.client, self.burst = client, burst
        self.external_only = not burst

    def start(self, interface, index, freqs, passive, take):
        """0, or the error number Linux gave. A helper from before bursts runs the whole scan before it answers."""
        from .radio_helper import HelperError
        try:
            if self.burst:
                return int(self.client.request("burst", iface=interface, freqs=list(freqs), passive=passive, take=take,
                                               timeout=8.0).get("errno", 0))
            self.client.request("scan", iface=interface, freqs=list(freqs))
            return None
        except HelperError as exc:
            words = str(exc).lower()
            if "busy" in words or "(-16)" in words:
                return errno.EBUSY
            if "(-100)" in words or "network is down" in words:
                return errno.ENETDOWN
            if "(-22)" in words or "not allowed" in words:
                return errno.EINVAL
            if "did not answer" in words or "stopping" in words:
                raise wifi.ScanUnavailable("%s: %s" % (interface, str(exc)[:60])) from None
            raise Unsupported(errno.EIO, str(exc)[:80]) from None

    def country(self, code):
        from .radio_helper import HelperError
        for more in ({"replace": True}, {}):        # a helper from before `replace` only fills in a missing country
            try:
                return self.client.request("set_country", country=code, timeout=8.0, **more).get("changed", False)
            except HelperError:
                continue
        return False


class RootStart:
    """Starts bursts itself. Only root may."""
    external_only = False

    def __init__(self):
        self.link, self.lock = nl80211.Netlink(), threading.Lock()

    def start(self, interface, index, freqs, passive, take):
        with self.lock:
            try:
                nl80211.trigger(self.link, index, freqs, passive)
                return 0
            except OSError as exc:
                if exc.errno in (errno.EPERM, errno.EOPNOTSUPP):
                    raise Unsupported(exc.errno, "not allowed to scan") from None
                return exc.errno or errno.EIO

    def country(self, code):
        with self.lock:
            try:
                nl80211.set_country(self.link, code)
                return True
            except OSError:
                return False


def starter(client=None):
    """What can start bursts here, or None."""
    if os.name == "nt" or not hasattr(socket, "AF_NETLINK"):
        return None
    if client is not None:
        from .radio_helper import HelperError
        try:
            hello = client.request("hello", timeout=5)
        except HelperError:
            return None
        known = hello.get("features") or ()
        return HelperStart(client, "burst_v1" in known) if "burst_v1" in known or "scan_freqs" in known else None
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            return RootStart()
        except OSError:
            return None
    return None


def wanted(factory, cfg):
    """Direct scans on, with the app's own Wi-Fi fleet: then the channels are shared in bursts."""
    return factory is wifi.WifiFleet and os.name != "nt" and bool(cfg.get("direct_scan"))


def pool(client, cfg):
    start = starter(client)
    if start is None:
        return None
    bands = str(cfg.get("wifi_bands") or "all")
    bands = None if bands == "all" else tuple(bands.split("+"))
    return Pool(start, str(cfg.get("country") or "") if cfg.get("country_set") else "", bands,
                picked=bool(cfg.get("country_picked")))


class Pool:
    """What the radios of one wardrive share: the conductor, the networks met so far and the country."""

    def __init__(self, start, country="", bands=None, clock=time.monotonic, picked=False, speed=None):
        self.start, self.bands, self.clock = start, bands, clock
        self.conductor = Conductor()
        self.country = country.upper() if len(country) == 2 and country.isalpha() else ""
        self.held = picked             # whether this drive runs with that country, and gets it back when Linux drops it
        self.online = set()            # the radios that carry a network connection
        self.speed = speed             # what says how fast this drive goes, in metres a second
        self.moving, self._paced = False, -1e9
        self.seen = set()
        self.lock = threading.Lock()
        self.free = threading.Condition()
        self._asked = -1e9

    def fresh(self, networks):
        """({MHz: heard}, {MHz: not met before}, {6 GHz MHz: access points that others name there and nobody has heard})."""
        heard, new, near, named = {}, {}, {}, set()
        with self.lock:
            if len(self.seen) > MAX_SEEN:
                self.seen.clear()
            for net in networks:
                freq = net["frequency"]
                heard[freq] = heard.get(freq, 0) + 1
                if net["bssid"] not in self.seen:
                    self.seen.add(net["bssid"])
                    new[freq] = new.get(freq, 0) + 1
                    for at in {at for at, bssid in net.get("near") or () if not bssid}:
                        near[at] = near.get(at, 0) + 1         # the report leaves out which: counted once
                named |= {(at, bssid) for at, bssid in net.pop("near", None) or () if bssid}
            for at, bssid in named:
                if bssid not in self.seen:
                    near[at] = near.get(at, 0) + 1
        return heard, new, near

    def pace(self):
        """Tell the conductor how soon access points are out of earshot again. Without a fix the last word stands."""
        now = self.clock()
        if self.speed is None or now - self._paced < PACE_EVERY:
            return
        self._paced = now
        speed = self.speed()
        if isinstance(speed, (int, float)) and 0 <= speed < 150:
            self.moving = speed >= MOVING
            self.conductor.pace(EARSHOT / max(speed, 0.5))

    def released(self):
        with self.free:
            self.free.notify_all()

    def keep_country(self, link):
        """With no country Linux keeps 6 GHz and more switched off: tell it the one from Settings. It also goes back to
        what the computer started with, sometimes a country without 6 GHz, when the network that announced yours is
        out of reach: then the drive gets it back. A system that had another country from the start keeps it, unless
        yours was picked by hand."""
        now = self.clock()
        if not self.country:
            return False
        code = nl80211.country(link)
        if code == self.country:
            self.held = True
            return False
        if code not in WORLD and not self.held or now - self._asked < 15.0:
            return False
        self._asked = now
        self.held = bool(self.start.country(self.country)) or self.held
        return True

    def status(self):
        return self.conductor.status(self.clock())


class BurstScanner:
    """One radio. scan() runs one burst and returns what it heard; the fleet calls it again at once."""
    burst = True

    def __init__(self, adapter, pool, netlink=nl80211.Netlink, clock=time.monotonic,
                 boottime=lambda: time.clock_gettime(time.CLOCK_BOOTTIME), sys_net=SYS_NET):
        self.adapter, self.pool = adapter, pool
        self.interface = adapter["interface"]
        self.netlink, self.clock, self.boottime, self.sys_net = netlink, clock, boottime, sys_net
        self.method, self.last_error = "burst", ""
        self.sweeps, self.last_sweep_seconds = 0, None
        self.adaptive_state = ""
        self.gone = threading.Event()
        self.link = self.events = None
        self.wiphy = None
        self._read_at, self._channels_at, self._trouble = None, -1e9, 0
        self._heard = {}
        self._carried, self._left_alone = False, None    # had a connection at the last look, and until when to wait
        self.fallback = None           # an old-style scanner once bursts have proved impossible on this radio

    def _sys(self, *names):
        try:
            with open(os.path.join(self.sys_net, self.interface, *names), encoding="ascii", errors="replace") as handle:
                return handle.read().strip()
        except OSError:
            return ""

    def _index(self):
        try:
            return int(self._sys("ifindex"))
        except ValueError:
            raise wifi.ScanUnavailable("%s is gone" % self.interface) from None

    def _open(self):
        if self.link is None:
            try:
                self.link = self.netlink()
                self.events = self.netlink(groups=("scan", "regulatory"))
            except OSError as exc:
                raise Unsupported(exc.errno, "no Wi-Fi control in Linux") from None

    def _online(self):
        return self._sys("operstate") == "up"

    def _channels(self, now):
        """What this radio may listen to now. Read again when the country changes and every REREAD seconds."""
        if now - self._channels_at < REREAD:
            return
        self._channels_at = now
        try:
            wiphy = int(self._sys("phy80211", "index"))
        except ValueError:
            raise wifi.ScanUnavailable("%s is gone" % self.interface) from None
        if self.pool.keep_country(self.link):
            time.sleep(0.3)
        found = nl80211.channels(self.link, wiphy).get(wiphy) or {}
        usable = {f: {"passive": c["passive"]} for f, c in found.items()
                  if not c["off"] and (2412 <= f <= 2484 or 5150 <= f <= 7115)}
        kept = {f: c for f, c in usable.items() if self.pool.bands is None or band(f) in self.pool.bands}
        usable = kept or usable
        if not usable:
            raise wifi.ScanUnavailable("%s: Linux allows no channel" % self.interface)
        self.adapter = dict(self.adapter, bands=[b for b in ("2.4", "5", "6") if any(band(f) == b for f in usable)])
        self.pool.conductor.set_radio(self.interface, usable, self._duty(), now)

    def _duty(self):
        if self.interface not in self.pool.online:
            return 1.0
        free = set(self.pool.conductor.radios) - self.pool.online
        return SPARED_DUTY if free and not self.pool.moving else ONLINE_DUTY

    def _reconnecting(self, now):
        """Whether the system needs this radio for itself: it has just lost its connection and looks for it. Once that
        took too long, as on a drive away from home, the radio scans like any other."""
        online = self._online()
        if online != self._carried:
            self._carried, self._channels_at = online, -1e9
            self._left_alone = None if online else now + RECONNECT
        (self.pool.online.add if online else self.pool.online.discard)(self.interface)
        return self._left_alone is not None and now < self._left_alone

    def scan(self):
        if self.fallback is not None:
            return self.fallback.scan()
        try:
            return self._burst()
        except Unsupported as exc:
            self._release()             # not close(): that would end this radio's loop, and the old way with it
            self.fallback = wifi.AdapterScanner(self.adapter)
            self.last_error = str(exc)[:80]
            return self.fallback.scan()
        except wifi.ScanUnavailable:
            # Off, gone or stuck: the other radios take its channels until it answers again.
            self.pool.conductor.remove_radio(self.interface, self.clock())
            self._channels_at = -1e9
            raise

    def _burst(self):
        self._open()
        index, now = self._index(), self.clock()
        for command, _ in self._drain():
            if command in (nl80211.REG_CHANGE, nl80211.WIPHY_REG_CHANGE, None):
                self._channels_at = -1e9
        if self._reconnecting(now):
            self.gone.wait(0.25)
            return []
        self.pool.pace()
        self._channels(now)
        piece = self.pool.conductor.next(self.interface, now)
        if piece is None:
            with self.pool.free:
                self.pool.free.wait(0.1)
            return []
        done, ok, blame, networks = False, False, True, []
        began = self.boottime()
        try:
            take = bool(self.adapter.get("external")) and not self._online()
            code = self.pool.start.start(self.interface, index, piece.freqs, piece.passive, take)
            if code == errno.EBUSY:
                # Another program is scanning with this radio. What that scan hears is as good as ours.
                blame = False
                self._wait(index, FOREIGN_WAIT)
                networks = self._read(index, self._read_at or began)
                self.method = "shared"
            elif code:
                blame = code == errno.EINVAL
                if code in (errno.EPERM, errno.EOPNOTSUPP):
                    blame = False
                    raise Unsupported(code, os.strerror(code))
                if code != errno.EINVAL:
                    raise wifi.ScanUnavailable("%s %s" % (self.interface, WORDS.get(code, os.strerror(code))))
            else:
                ended = nl80211.RESULTS if code is None else self._wait(index, min(LONGEST_WAIT, 4.0 + 0.5 * len(piece.freqs)))
                if ended is None:
                    blame = False
                    self._trouble += 1
                    raise wifi.ScanUnavailable("%s did not finish a scan" % self.interface)
                ok = ended == nl80211.RESULTS
                self._trouble = 0 if ok else self._trouble + 1
                blame = self._trouble >= 3
                networks = self._read(index, began)
                self.method = "burst"
            now = self.clock()
            heard, new, near = self.pool.fresh(networks)
            self.pool.conductor.done(piece, now, now - piece.began, ok, heard, new, blame)
            done = True
            if near:
                self.pool.conductor.hint(near, now)
            if ok:
                self.sweeps += 1
                self.last_sweep_seconds = now - piece.began
            return networks
        finally:
            if not done:
                self.pool.conductor.done(piece, self.clock(), ok=False, blame=blame)
            self.pool.released()

    def _drain(self):
        found = []
        for _ in range(64):
            batch = self.events.events(0)
            if not batch:
                break
            found += batch
        return found

    def _wait(self, index, seconds):
        """RESULTS or ABORTED once this radio's scan is over, None when it is not within `seconds`."""
        until = self.clock() + seconds
        while not self.gone.is_set():
            left = until - self.clock()
            if left <= 0:
                return None
            for command, about in self.events.events(min(left, 0.5)):
                if command in (nl80211.REG_CHANGE, nl80211.WIPHY_REG_CHANGE, None):
                    self._channels_at = -1e9
                if command in (nl80211.RESULTS, nl80211.ABORTED) and about == index:
                    return command
        return None

    def _read(self, index, began):
        """Networks heard since the last look: each sighting once, with how long ago it was."""
        since = began - GRACE
        self._read_at = self.boottime()
        try:
            networks, _ = nl80211.heard(self.link, index, since, self._read_at)
        except OSError as exc:
            raise wifi.ScanUnavailable("%s: %s" % (self.interface, exc.strerror or exc)) from None
        fresh, before, now = [], self._heard, {}
        for net in networks:
            key = net["bssid"], net["frequency"]
            at = now[key] = net.pop("heard_at")
            if at - before.get(key, -1e9) < 0.05:
                continue               # the same frame, read again with this burst
            net["channel"] = wifi.channel_of(net["frequency"]) or net.pop("ds", None)
            net.pop("ds", None)
            net["band"] = wifi.band_of(net["frequency"])
            net["capabilities"] = wifi.capabilities(net)
            net["security"] = wifi.security_label(net)
            net["interface"] = self.interface
            net["lag"] = net["last_seen_ms"] / 1000.0
            fresh.append(net)
        self._heard = now
        return fresh

    def close(self):
        self.gone.set()
        self._release()

    def _release(self):
        self.pool.online.discard(self.interface)
        self.pool.conductor.remove_radio(self.interface, self.clock())
        for link in (self.link, self.events):
            if link is not None:
                link.close()
        self.link = self.events = None
