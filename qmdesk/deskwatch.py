"""Drive Alerts with the desktop app's own checks added: the network checks of wids.py and a car following you,
heard through its tyre sensors (sensors.py).

The engine's Drive Alerts stay as they are. This adds kinds to its tables once, at start (register), and a
subclass that feeds each sweep to the network checks as well. Every new kind is an incident, so it is listed,
logged, shown and sounded exactly like the engine's evil twin and deauth flood alerts.
"""

from collections import deque
import hashlib
import os
from pathlib import Path
import tempfile

from quartermaster import drive_watch, tones

from . import WINDOWS
from .paths import CACHE
from .wids import NetworkChecks

# kind: (label, short, plural for lists, plural for floods, priority, quiet seconds, tone)
KINDS = {
    "follower": ("Car following you?", "FOLLOW CAR", "Cars following you", "cars following you", 70, 1800.0,
                 "yelp"),
    "spoof": ("Spoofed network", "SPOOF", "Spoofed networks", "spoofed networks", 60, 1800.0, "yelp"),
    "karma": ("Karma AP", "KARMA", "Karma APs", "Karma APs", 55, 1800.0, "chirp"),
    "cryptodrop": ("Security dropped", "SEC DROP", "Security drops", "security drops", 50, 1800.0, "chirp"),
    "badname": ("Malformed network name", "BAD NAME", "Malformed names", "malformed names", 30, 3600.0, "blip"),
}
NEW_TYPES = tuple(KINDS)
HEARD_BY_SENSOR = "Sub-GHz sensor"

# An Axon body camera is a police officer nearby: it always gets the siren, loud enough to hear over the road.
AXON = "axon"
FLOCK = "flock"
AXON_GAP = 20.0             # seconds between two sirens: a patrol car going by is one siren, not a minute of them
# A Flock camera always caws too: also in the first minute of a drive, also right after another kind's tone, and
# with no hourly limit. Cameras stand in pairs and rows at one crossing, so one caw covers this many seconds.
FLOCK_GAP = 30.0
# The kinds that sound every time they are alerted, with the seconds between two of their tones.
ALWAYS = {AXON: AXON_GAP, FLOCK: FLOCK_GAP}
_UP, _DOWN = (620, 1500, 650, "tri", 1.0, "exp"), (1500, 620, 650, "tri", 1.0, "exp")
_YELP = [(700, 1700, 160, "tri", 1.0, "lin"), (1700, 700, 160, "tri", 1.0, "lin")]
# Two slow wails and a quick yelp, like a patrol car: about three and a half seconds.
SIREN = ("Siren", [_UP, _DOWN, _UP, _DOWN] + _YELP * 3)


def register():
    """Add the new kinds to the engine's tables. Safe to call more than once."""
    for kind, (label, short, names, floods, priority, quiet, tone) in KINDS.items():
        drive_watch.LABELS.setdefault(kind, label)
        drive_watch.SHORT.setdefault(kind, short)
        drive_watch.NAMES.setdefault(kind, names)
        drive_watch.FLOOD_NAMES.setdefault(kind, floods)
        drive_watch.PRIORITY.setdefault(kind, priority)
        drive_watch.QUIET.setdefault(kind, quiet)
        drive_watch.INCIDENTS.setdefault(kind, kind)
        drive_watch.DEFAULT_TONES.setdefault(kind, tone)
    drive_watch.HEARD_BY.setdefault("sensor", HEARD_BY_SENSOR)
    drive_watch.DEFAULT_TONES[AXON] = "siren"
    tones.TONES["siren"] = SIREN
    # A Flock camera caws like a crow, in a wardrive and in Recon (sounds.py makes the sound).
    from . import sounds
    sounds.register()
    drive_watch.DEFAULT_TONES[FLOCK] = sounds.CROW
    missing = tuple(kind for kind in NEW_TYPES if kind not in drive_watch.TYPES)
    if missing:
        drive_watch.TYPES = tuple(drive_watch.TYPES) + missing


class DeskWatch(drive_watch.DriveWatch):
    """The engine's Drive Alerts, with the network checks fed every sweep, and tyre sensor followers."""

    def __init__(self, cfg, gps, root, my_networks=(), **kwargs):
        self.checks = NetworkChecks(my_networks)
        super().__init__(cfg, gps, root, **kwargs)

    def set_networks(self, entries):
        """Your networks changed in Settings: takes effect with the next sweep."""
        self.offer_internal(("networks", list(entries or ())))

    def offer_internal(self, item):
        try:
            self._put(item, "sweep")
        except Exception:
            pass

    def offer_follower(self, follow):
        """From the sensor thread: a tyre sensor heard along your route like a car behind you."""
        try:
            self._put(("follower", dict(follow)), "follower")
        except Exception:
            pass

    def _process(self, item):
        kind, payload = item
        if kind == "networks":
            self.checks.set_networks(payload)
            return
        if kind == "follower":
            name = "%s %s" % (payload.get("model") or "Tyre sensor", payload.get("id") or "")
            return self._incident("follower", payload.get("key"), payload.get("evidence", ""), name.strip(),
                                  payload.get("level"), "sensor", address=str(payload.get("key") or ""))
        if kind == "sweep":
            for found in self.checks.observe(payload, self.monotonic()):
                self._incident(found.kind, found.tag, found.evidence, found.name, found.rssi, "wifi",
                               address=found.address)
        return super()._process(item)


    def _sound(self, category, now):
        """Axon body cameras (the siren) and Flock cameras (the crow): a tone every time one is alerted, from the very
        start of the drive, with only a short gap between two of the same kind and no hourly limit. The engine
        would hold a Flock caw back in a drive's first minute, within 8 s of any other tone, and after 30 tones in
        an hour. Everything else sounds as the engine decides."""
        gap = ALWAYS.get(category)
        if gap is None:
            return super()._sound(category, now)
        s = self.settings
        tone = s["sounds"].get(category) or drive_watch.DEFAULT_TONES.get(category, "blip")
        if not s["tones"] or category in s["mute"] or tone == "silent" or not tones.valid_selection(tone):
            return False
        if now - self._tone_at.get(category, -1e9) < gap:
            return False
        priority = drive_watch.TONE_PRIORITY.get(category, 99 if category == AXON else 97)
        if not self.player.play(tone, s["volume"], kind=category, priority=priority):
            self.no_speaker = self.no_speaker or not self.player.available()
            return False
        self._tone_at[category] = now
        self._tones.append((now, False))
        self._kind_tones.setdefault(category, deque()).append(now)
        return True


class ReconSound:
    """Recon's alert sound: the siren for an Axon body camera, the crow for a Flock camera and ADULT DEVICE's own
    tone (or whatever tone Settings gives those kinds in Drive Alerts), the usual beep for everything else."""

    # The kinds that sound as they do in a wardrive, with how long to wait before the same kind sounds again.
    OWN_TONE = {AXON: AXON_GAP, FLOCK: FLOCK_GAP, "adult": 60.0}

    def __init__(self, player, recon=lambda: None, clock=None):
        import time
        self.player = player
        self.recon = recon
        self.clock = clock or time.monotonic
        self._at = {}

    def tone_for(self, kind, cfg):
        if not isinstance(cfg, dict):
            cfg = {}
        chosen = (cfg.get("drive_alert_sounds") or {}).get(kind)
        if chosen == "silent" or kind in (cfg.get("drive_alert_mute") or ()) or cfg.get("drive_alert_tones") is False:
            # Turned off for wardrive alerts, any of the three ways: Recon still beeps, as it does for every kind.
            return "beep"
        if tones.valid_selection(chosen):
            return chosen
        return drive_watch.DEFAULT_TONES.get(kind, "beep")

    def play(self, volume="medium"):
        recon = self.recon()
        alerts = getattr(recon, "alerts", None)
        latest = alerts[0] if alerts else None
        kind = latest.get("category") if isinstance(latest, dict) else None
        if kind in self.OWN_TONE:
            now = self.clock()
            if now - self._at.get(kind, -1e9) < self.OWN_TONE[kind]:
                return False
            self._at[kind] = now
            tone = self.tone_for(kind, getattr(recon, "cfg", None))
            return self.player.play(tone, volume, kind=kind, priority=drive_watch.TONE_PRIORITY.get(kind, 95))
        return self.player.play("beep", volume, kind="recon")


def tone_folder():
    """Where the tones are rendered: named after how they sound, so a changed tone is never played from an old
    copy of it."""
    shape = hashlib.sha1(repr(sorted(tones.TONES.items())).encode()).hexdigest()[:10]
    if WINDOWS:
        return CACHE / ("tones-" + shape)
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    return base / ("quartermaster-desktop-tones-%d-%s" % (os.getuid(), shape))


def factory(my_networks):
    """What the engine's Wardrive takes as its alerts class, with your networks from the desktop settings."""
    def make(cfg, gps, root, **kwargs):
        return DeskWatch(cfg, gps, root, my_networks=my_networks(), **kwargs)
    return make

