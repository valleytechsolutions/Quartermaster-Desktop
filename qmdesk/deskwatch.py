"""Drive Alerts with the desktop app's own checks added: the network checks of wids.py and a car following you,
heard through its tyre sensors (sensors.py).

The engine's Drive Alerts stay as they are. This adds kinds to its tables once, at start (register), and a
subclass that feeds each sweep to the network checks as well. Every new kind is an incident, so it is listed,
logged, shown and sounded exactly like the engine's evil twin and deauth flood alerts.
"""

from quartermaster import drive_watch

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


def factory(my_networks):
    """What the engine's Wardrive takes as its alerts class, with your networks from the desktop settings."""
    def make(cfg, gps, root, **kwargs):
        return DeskWatch(cfg, gps, root, my_networks=my_networks(), **kwargs)
    return make

