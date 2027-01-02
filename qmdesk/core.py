"""The desktop app's controller: the Quartermaster engine without any screen.

The same Wardrive, Recon, Drive Alerts, tones, WiGLE logs, uploads, nodes and settings as the CardputerZero and the
Pi run. The windows only read from here and call into here, so a new engine feature reaches the desktop app as soon
as the windows show it.
"""

from collections import OrderedDict, deque
from fnmatch import fnmatch
import hashlib
import math
import os
from pathlib import Path
import random
import tempfile
import threading
import time
import weakref

from quartermaster import accounts, adsb, config, flasher, mesh, recon, tones, unlocated, uploads, wigle
from quartermaster.wifi_names import NameHistory
from quartermaster.ble import scanner as platform_ble
from quartermaster.engine import DEFAULT_ROOT, Wardrive
from quartermaster.recon_engine import ACTIVE_SECONDS, Recon as EngineRecon
from quartermaster.tracker import BLE, BT, WIFI

from . import WINDOWS, enginefit, hackrf_aircraft, recordings, sdrset, sdrtools, sensors
from .bluetooth import AllBle
from .deskwatch import ReconSound, factory as alerts_factory, tone_folder
from .devices import FlashJob, HardwareWatch, flash_targets
from .locate import Locator, bearing_distance
from .logbook import LORA_GLOB
from .prefs import PATH as PREFS_PATH, Prefs

enginefit.apply()

ROUTE_EVERY_M = 6.0          # a new route point once the car has moved this far
MOVING_MPS = 1.0             # m/s: slower than this, the GPS course is noise
HEAT_EVERY = 3.0             # seconds between heat map rebuilds
LIVE_LIMIT = 400             # rows in the live list
LIVE_CACHE_QUERIES = 8
HUNT_LIMIT = 600


class Recon(EngineRecon):
    """Desktop device views and a shared bounded classification cache."""

    CACHE_LIMIT = 8000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cache = OrderedDict()
        self._classification_lock = threading.Lock()

    def classify(self, transport, item):
        if transport == "wifi":
            frame = bytes(item.get("frame") or b"")
            if frame:
                hopping = bool(item.get("hopping"))
                key = ("frame", item["bssid"], hashlib.blake2s(frame, digest_size=16).digest(), hopping)
                classify = lambda: recon.classify_wifi(item["bssid"], frame=frame, hopping=hopping)
            else:
                key = ("wifi", item["bssid"], item.get("ssid", ""))
                classify = lambda: recon.classify_wifi(item["bssid"], item.get("ssid", ""))
        else:
            ad = bytes(item.get("raw_ad") or recon.advertisement_from_properties(
                item.get("name"), item.get("uuids", ()), item.get("manufacturer"), item.get("service_data")))
            key = ("ble", item["address"], item.get("address_type", 1), ad)
            classify = lambda: recon.classify_ble(item["address"], item.get("address_type", 1), ad)
        with self._classification_lock:
            result = self._cache.get(key)
            if result is not None:
                self._cache.move_to_end(key)
                return result
        result = classify()
        with self._classification_lock:
            self._cache[key] = result
            self._cache.move_to_end(key)
            while len(self._cache) > self.CACHE_LIMIT:
                self._cache.popitem(last=False)
        return result

    def device_list(self, show_all=False, sort="threat", histories=True):
        """The engine's list, a copy of each device. histories=False copies the signal history of flagged devices
        only: the Recon page reads it for them alone, and copying the last 60 readings of 3,000 devices every
        second was most of what the page cost."""
        if histories:
            return super().device_list(show_all, sort)
        with self.lock:
            items = []
            for d in self.devices.values():
                if d.get("category"):
                    items.append(dict(d, rssi_history=list(d["rssi_history"])))
                elif show_all:
                    items.append(dict(d, rssi_history=()))
        now = self.clock()
        if sort == "signal":
            items.sort(key=lambda d: d.get("rssi") if d.get("rssi") is not None else -999, reverse=True)
        elif sort == "recent":
            items.sort(key=lambda d: d["last_seen"], reverse=True)
        else:
            items.sort(key=lambda d: (now - d["last_seen"] < ACTIVE_SECONDS, d.get("follow", False),
                                      d.get("confidence", 0), recon.PRIORITY.get(d.get("category"), 0),
                                      d.get("rssi") or -999), reverse=True)
        return items

    def heard_since(self, when):
        """(transport, address, rssi, last heard) of each device heard at or after `when`: what the locator needs,
        without copying every device."""
        with self.lock:
            return [(d["transport"], d["address"], d.get("rssi"), d["last_seen"]) for d in self.devices.values()
                    if d.get("last_seen", 0) >= when]


def distance_m(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def bearing(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


KIND_NAMES = {WIFI: "Wi-Fi", BLE: "BLE", BT: "Bluetooth"}


def device_row(device, now):
    """What the live list shows of one tracker device."""
    best = device.best or device.unlocated_best
    return {"kind": device.kind, "type": KIND_NAMES.get(device.kind, device.kind), "name": device.name or "",
            "previous_name": device.previous_name if not device.name else "",
            "mac": device.mac, "channel": device.channel, "band": device.band or "", "security": device.security or "",
            "rssi": device.rssi, "best": best[0] if best else None, "sightings": device.sightings,
            "first": device.first_seen, "last": device.last_seen, "age": max(0.0, now - device.last_seen),
            "since": max(0.0, now - device.first_seen),
            "lat": best[1] if best else None, "lon": best[2] if best else None, "ignored": device.ignored}


class Controller:
    """Owns the engine objects for one run of the app."""

    def __init__(self, cfg=None, gps=None, root=DEFAULT_ROOT, demo=False, config_path=None, wifi_names=None):
        self.demo = demo
        self.root = Path(root)
        self.logs_dir = self.root / "logs"
        self.config_path = config_path
        tones.use_folder(self.root / "tones")
        self.wifi_names = wifi_names if wifi_names is not None else (None if demo else NameHistory(self.root))
        if self.wifi_names is not None and not demo:
            self.wifi_names.start()
        self.cfg = cfg if cfg is not None else config.load(config_path or config.PATH)
        self.prefs = Prefs(None if demo else PREFS_PATH)
        self.player = tones.Player(directory=None if demo else tone_folder())
        self.nodes = None
        self.cap = None
        self._calls = deque()
        self.flash_job = None
        self.wifi_country = None
        if demo:
            self.cfg.update(auto_upload=False, adsb=False, lora=False, power_guard=False, deep_scan=False,
                            country_set=True)
            self.gps = gps or DemoGps()
            self.world = DemoWorld(self.gps)
            self._factory = lambda: Wardrive(self.cfg, self.gps, root=self.root, adapters=DEMO_ADAPTERS,
                                             ble=DemoBle(self.world), fleet=self.world.fleet, player=self.player,
                                             deep=None, guard=None, display_profile="desktop",
                                             alerts=alerts_factory(self.my_networks), wifi_names=self.wifi_names)
            self.recon = Recon(self.cfg, self.gps, root=self.root, adapters=DEMO_ADAPTERS, ble=DemoBle(self.world),
                               fleet=self.world.fleet, sound=ReconSound(self.player, lambda: self.recon), deep=None,
                               wifi_names=self.wifi_names)
        else:
            from quartermaster.nodes import NodeManager
            if WINDOWS:
                self.cfg.update(wifi_adapters="all", deep_scan=False, direct_scan=False, radio_tuning=False,
                                power_guard=False, adaptive_wardriving=False)
            if not self.cfg.get("country_set"):
                # The country decides the Wi-Fi channels: without one, 6 GHz stays off. The time zone names it.
                from . import country
                found = country.guess({code for code, _ in config.COUNTRIES})
                if found:
                    self.cfg.update(country=found, country_set=True)
                    self.save()
            self.gps = gps
            self.world = None
            try:
                self.nodes = NodeManager(self.cfg)
                # The node thread reports changes; they are saved on the window's thread.
                self.nodes.on_change = lambda entries: self.later(lambda: self.change("nodes", self.nodes.entries()))
                self.nodes.on_key = lambda key: self.later(lambda: self.change("cluster_key", key))
            except Exception:
                self.nodes = None
            bluetooth_scanner = platform_ble if WINDOWS else AllBle
            self._factory = lambda: Wardrive(self.cfg, self.gps, root=self.root, nodes=self.nodes, cap=self.cap,
                                             player=self.player, display_profile="desktop", ble=bluetooth_scanner(),
                                             alerts=alerts_factory(self.my_networks), wifi_names=self.wifi_names,
                                             **hackrf_aircraft.drive_options(self.prefs))
            self.recon = Recon(self.cfg, self.gps, root=self.root, nodes=self.nodes, ble=bluetooth_scanner(),
                               sound=ReconSound(self.player, lambda: self.recon), wifi_names=self.wifi_names)
        if demo:
            from .demohw import DemoFlasher, DemoNodes, demo_hardware
            self.nodes = DemoNodes()
            self.flasher_class = DemoFlasher
            self.hw = HardwareWatch(reader=lambda: demo_hardware(DEMO_ADAPTERS))
        else:
            self.flasher_class = flasher.Flasher
            self.hw = HardwareWatch()
        from .nodemode import NodeModes
        if demo:
            from .demohw import DemoCountry, DemoHelper
            self.node_modes = NodeModes(self.cfg, self._scan_now, connect=lambda: (DemoHelper(), "ready", ""),
                                        country=DemoCountry(), windows=False)
        else:
            self.node_modes = NodeModes(self.cfg, self._scan_now)
        from .sendlogs import Uploader
        self.uploader = Uploader(self.root, self.cfg, active=self.active_log)
        self.lora = None
        self.demo_lora = None
        try:
            from . import lora
            self.lora = lora.Hub(self.logs_dir, gps=self.gps_fix, active_log=self.active_log,
                                 on_change=self.hw.add_change, gps_source=lambda: self.cfg.get("gps_source", "auto"),
                                 enabled=bool(self.prefs.get("lora", True)), max_hdop=self.cfg.get("gps_max_hdop") or None,
                                 messages_path=None if demo else PREFS_PATH.with_name("lora-messages.json"),
                                 hosts=self.prefs.get("lora_hosts", []), capture=self._lora_capture(),
                                 keys=self.prefs.get("lora_keys", []))
            if demo:
                self.lora.scanning = False
                self.demo_lora = lora.DemoLora(self.lora, self.gps)
        except Exception:
            self.lora = None
        from .stats import PATH as STATS_PATH, Stats
        self.stats = Stats(None if demo else STATS_PATH)
        self.drive = None
        self.recording_revision = 0
        from .signalmarks import SignalMarks
        self.marks = SignalMarks(None if demo else self.root / "device-history" / "bookmarks.json")
        self._marks_heard = {}
        self.session = 0           # counts drives and Recon sessions
        self.drive_began = None    # when the drive of this run last started, epoch seconds
        self._live_source = None
        self._live_rows = OrderedDict()
        self._hunt_rows = None
        self.sky = None
        self.sky_by_drive = None   # the wardrive the aircraft viewer was opened for, to show planes on its map
        self._sky_declined = None  # the wardrive whose planes were turned off on the Aircraft page
        self._sky_resume = False   # the RTL-SDR tab was listening when a wardrive took its stick: back after it
        self.last_summary = None
        self.route = []           # [(lat, lon, found_here)]
        self.heat = []            # [(lat, lon, weight)]
        self.points = []          # [(lat, lon, kind, band)]: where each device was heard best
        self._heat_at = 0.0
        self._last_total = 0
        self._heading = None
        self._trail = deque(maxlen=64)     # (wall time, lat, lon): where you were, to place each reading
        self._ticked = 0.0
        self.locator = Locator()
        self._lock = threading.Lock()
        self.nav = None           # guidance.Navigator while a plan is driven with turn-by-turn directions
        self.nav_path = ""        # the plan file being driven
        self.roads = None         # roads.RoadNetwork the way back to a plan is found on
        self.voice = None
        self.progress = None      # plans.Progress of the plan on the Wardrive map: what of it is driven, kept on disk
        self.progress_kept = []   # and of plans on the map earlier in this drive: taken back too if it is thrown away
        self.on_plan_end = None   # called with the navigator when directions reach the end: words to say after that
        self._end_told = None     # the navigator whose end was said
        # Sub-GHz sensors through rtl_433, as Kismet takes them in: one hub for the whole run of the app.
        self.sensor_hub = sensors.SensorHub(mine=self.prefs.get("my_sensors", []), on_follow=self._sensor_follow)
        self.sensor_listener = None
        self.sensor_by_drive = False
        self.sensor_note = ""
        # Listen: rtl_fm on a free RTL-SDR stick, receive only (listen.py).
        self.listener = None
        self.listen_note = ""
        # The other tools of the RTL-SDR tab (sdrtools.py): the spectrum scan, the stick's own check, and lines about
        # a stick that changed hands. What the Stick tab sets is used by every tool, the engine's rtl_adsb too.
        self.spectrum, self.spectrum_note, self.stick_job, self.stick_notes = None, "", None, []
        # What Radio and the Waterfall recorded (recordings.py).
        self.recordings = recordings.Library(self.root / "listen", self.gps_fix)
        self.receiver, self.receiver_note, self.receiver_ending = None, "", None        # the Waterfall tab's live receiver
        if not demo:
            self._sdr_defaults()
        sdrset.load(self.prefs)
        # The aircraft the RTL-SDR tab hears outside a wardrive, saved for WDGWars and Wardrift (airlog.py). A
        # wardrive logs its own.
        from .airlog import AirLog
        self.airlog = None if demo else AirLog(self.logs_dir, self._sky_to_log, self.gps_fix)

    # Life
    def start(self):
        if not self.demo:
            if not WINDOWS:
                threading.Thread(target=self._set_wifi_country, daemon=True, name="wifi-country").start()
            from .acdb import AIRCRAFT
            threading.Thread(target=AIRCRAFT.prepare, daemon=True, name="aircraft-types").start()
        self.hw.start()
        if self.nodes is not None:
            self.nodes.start()
        if not self.demo:
            self.uploader.start()
        if self.airlog is not None:
            self.airlog.start()
        if self.lora is not None:
            self.lora.start()
        if self.demo_lora is not None:
            self.demo_lora.start()

    def _lora_capture(self):
        """The Capture tab's settings; the region is first guessed from the country, as the Wi-Fi channels are."""
        from . import lorapipe
        region = self.prefs.get("lorapipe_region") or lorapipe.region_for(self.cfg.get("country"))
        return {"region": region, "mode": self.prefs.get("lorapipe_mode", "hop"),
                "channel": self.prefs.get("lorapipe_channel", ""), "dwell": self.prefs.get("lorapipe_dwell", 30)}

    def _set_wifi_country(self):
        from . import country
        try:
            self.wifi_country = country.apply(self.cfg)
        except Exception:
            self.wifi_country = {"error": "could not reach the radio helper"}
        if self.wifi_country and self.wifi_country.get("changed"):
            from quartermaster import hardware
            hardware._phy_info.clear()      # read with the old country
            self.hw.refresh()               # the adapters' bands, with 6 GHz now on

    def later(self, call):
        """Run call on the window's thread, at the next tick."""
        self._calls.append(call)

    def close(self):
        try:
            self._close()
        finally:
            try:
                self.player.stop()
            finally:
                if self.wifi_names is not None:
                    self.wifi_names.close()

    def _close(self):
        # A wardrive that took the RTL-SDR tab's stick gives it back when it stops (_resume_sky): not while the app
        # closes, which would start a new rtl_adsb after the aircraft viewer was stopped, and leave it running.
        self._sky_resume = False
        self.node_modes.stop()
        self.stop_listen()
        sdrtools.close(self)
        self.stop_sensors()
        if self.sky is not None:
            self.sky.stop()
            self.sky = None
        if self.airlog is not None:
            self.airlog.stop()      # the aircraft heard so far become a file, uploaded on the next run
        self.stop_wardrive(upload=False)
        self.keep_progress()        # directions without a wardrive: what was driven of the plan is kept too
        self.stop_recon()
        if self.demo_lora is not None:
            self.demo_lora.stop()
        if self.lora is not None:
            self.lora.stop()
        self.uploader.stop()
        self.hw.stop()
        self.node_modes.stop(wait=True)     # the helper puts the adapter back before the app is gone
        if self.nodes is not None:
            self.nodes.stop()
        if self.world is not None:
            self.world.stop()

    @property
    def wardriving(self):
        return self.drive is not None and self.drive.state == "running"

    def _scan_now(self):
        return "the wardrive" if self.wardriving else "Recon" if self.recon_running else ""

    def _scan_can_start(self):
        """A node mode has the 6 GHz adapter and scans nothing else: a scan does not start beside it."""
        why = self.node_modes.blocks()
        if why:
            raise RuntimeError(why)

    @property
    def recon_running(self):
        return self.recon.state == "running"

    def active_log(self):
        return self.drive.active_log() if self.drive is not None else None

    # Settings, as App.change does on the CardputerZero
    def save(self):
        if self.demo:
            return True
        try:
            config.save(self.cfg, self.config_path or config.PATH)
            return True
        except OSError:
            return False

    def change(self, key, value):
        self.cfg[key] = value
        if key == "country":
            self.cfg["country_set"] = self.cfg["country_picked"] = True
            if self.nodes is not None:
                self.nodes.set_country(value)
            if not self.demo and not WINDOWS:
                threading.Thread(target=self._set_wifi_country, daemon=True, name="wifi-country").start()
        if key == "adsb":
            self.cfg["adsb_set"] = True
        saved = self.save()
        if key == "gps_source":
            if hasattr(self.gps, "select"):
                self.gps.select(value)
            elif hasattr(self.gps, "mode"):
                self.gps.mode = value
            if self.nodes is not None and not self.demo:
                self.nodes.gps_source = value
        if key == "gps_power" and hasattr(self.gps, "power"):
            self.gps.power = value
        if key == "ignore" and self.drive is not None:
            self.drive.set_ignore(value)
        if (key == "ignore" or key.startswith("drive_")) and self.wardriving:
            self.drive.set_alerts(self.cfg)
        if key == "auto_upload" and value:
            self.uploader.kick()
        self.recon.cfg = dict(self.cfg)
        return saved

    # Nodes and flashing
    def flash_blocked(self):
        if self.wardriving:
            return "Stop the wardrive first"
        if self.recon_running:
            return "Stop Recon first"
        return ""

    def flashing(self):
        return self.flash_job is not None and self.flash_job.state in ("starting", "writing")

    def flash_targets(self):
        return flash_targets(self.nodes, self.hw, self.cfg.get("gps_source", "auto"))

    def flash(self, target, mode, chip=None):
        """Start flashing a board, which must be the chip picked (when one was). Returns the job, or words saying
        why not."""
        blocked = self.flash_blocked()
        if blocked:
            return blocked + ". Flashing restarts the board."
        if self.flashing():
            return "Another board is being flashed"
        self.flash_job = FlashJob(self.nodes, target, mode, self.flasher_class, chip=chip).start()
        return self.flash_job

    # Wardrive
    def start_wardrive(self):
        if self.wardriving:
            return
        self._scan_can_start()
        if self.recon_running:
            self.stop_recon()
        if self.cfg.get("adsb", "auto") is not False:
            self._free_first_stick()
            if self.airlog is not None:
                # Before the drive starts: it finishes every aircraft journal it finds, and logs the planes now.
                self.airlog.finish()
        self.drive = self._factory()
        self.route, self.heat, self.points, self._last_total, self._heading = [], [], [], 0, None
        self.progress_kept = []
        self.locator = Locator()
        self.session, self.drive_began = self.session + 1, time.time()
        self.drive.start()
        if self.prefs.get("sensors", "auto") == "auto" and not self.sensors_running():
            self.sensor_by_drive = self.start_sensors() == ""

    def _free_first_stick(self):
        """The wardrive logs aircraft with the first stick: what holds it now lets go before the drive starts, so the
        drive's receiver gets it at once instead of retrying half a minute later. Done here and now, not on a thread.
        With a second stick plugged in, Radio uses that one and both run."""
        sky = self.sky
        if sky is not None and not self.demo:
            try:
                st = sky.status()
            except Exception:
                st = {}
            if not st.get("shared") and getattr(sky, "proc", None) is not None:
                # The Aircraft page's own rtl_adsb: the viewer comes back on the drive's receiver (_follow_drive_sky),
                # and listening on its own stick comes back when the drive ends (stop_wardrive).
                self.sky, self.sky_by_drive = None, None
                self._sky_resume = True
                try:
                    sky.stop()
                except Exception:
                    pass
        sdrtools.clear_first_stick(self)    # Radio, a spectrum scan, the stick's check and Sensors started by hand

    def stop_wardrive(self, upload=True, save=True):
        """End the wardrive. save=False throws it away: its log, summary, aircraft, mesh and alert files are removed,
        nothing is uploaded and no summary is kept."""
        drive = self.drive
        if drive is None or drive.state != "running":
            return None
        made = [] if save else self._drive_files(drive)
        if made:
            # Persist the small intent before any destructive stop. Failure leaves
            # the recording active; SQLite forgetting runs only on its worker.
            from . import devicehistory
            pending = [job for job in getattr(self, "_history_discards", ()) if not job.done.is_set()]
            pending.append(devicehistory.queue_forget(self.root, made))
            self._history_discards = pending
        if self.sky_by_drive is not None:
            self.sky_close()        # before the receiver it reads from goes
        drive.stop(save=save)
        # History may remain hidden for an entire drive and see "stopped"
        # both before and after it. Count completions independently of the UI.
        self.recording_revision = getattr(self, "recording_revision", 0) + 1
        self._resume_sky()
        if made:
            # Thrown away: its alerts must not stay on the Sightings map either.
            try:
                from . import sightings
                sightings.forget(self.root, made)
            except Exception:
                pass
        if self.sensor_by_drive:
            self.stop_sensors()
        if not save:
            self.keep_progress(forget=True)
            self.progress_kept = []
            self.last_summary = None
            self.route, self.heat, self.points = [], [], []
            return None
        self.keep_progress()
        self.progress_kept = []
        self.last_summary = drive.status()
        if upload and self.cfg.get("auto_upload", True) and not self.demo:
            self.uploader.kick()
        return self.last_summary

    @staticmethod
    def _drive_files(drive):
        """The logs a wardrive wrote: its WiGLE logs and its Drive Alerts log."""
        out = [Path(p) for p in (getattr(drive, "_made", None) or getattr(drive, "log_paths", None) or ())]
        for watch in getattr(drive, "_watches", ()) or ():
            if getattr(watch, "log_path", None) is not None:
                out.append(Path(watch.log_path))
        return out

    # Recon
    def start_recon(self):
        if self.recon_running:
            return
        self._scan_can_start()
        if self.wardriving:
            self.stop_wardrive()
        self.recon.cfg = dict(self.cfg)
        self.session += 1
        self.recon.start()

    def stop_recon(self):
        if self.recon_running:
            self.recon.stop()

    # What the windows read, once a second
    def gps_fix(self):
        if self.gps is None:
            return {"valid": False, "status": "no_fix", "source": "none"}
        return self.gps.snapshot()

    def status(self):
        if self.drive is not None:
            return self.drive.status(wait=False)
        return {"state": "idle", "gps": self.gps_fix(), "wifi": 0, "ble": 0, "total": 0, "bands": {},
                "security": {}, "sightings": 0, "rows": 0, "elapsed": 0}

    def channel_activity(self):
        """Every Wi-Fi channel's last visit and how many networks are near, while a wardrive runs; else None."""
        query = getattr(self.drive, "channel_activity", None)
        return query() if query is not None and self.wardriving else None

    def tick(self):
        """Grow the route, the heat map and the device locations. Called by the window's timer, once a second."""
        while self._calls:
            self._calls.popleft()()
        now = time.monotonic()
        if now - self._ticked < 0.8:
            return
        self._ticked = now
        self._follow_drive_sky()
        fix = self.gps_fix()
        if not fix.get("valid"):
            return
        here = (fix["latitude"], fix["longitude"])
        speed = fix.get("speed")
        track = fix.get("track")
        if isinstance(track, (int, float)) and isinstance(speed, (int, float)) and speed >= MOVING_MPS:
            self._heading = float(track)
        self._trail.append((time.time(), here[0], here[1]))
        self._feed_locator(here)
        self._guide(here, speed, track)
        if not self.wardriving:
            return
        total = self.drive.tracker.summary(wait=False)["total"]
        found, self._last_total = max(0, total - self._last_total), total
        if self.route:
            last = self.route[-1]
            moved = distance_m(last[:2], here)
            if moved < ROUTE_EVERY_M:
                self.route[-1] = (last[0], last[1], last[2] + found)
            else:
                self._heading = bearing(last[:2], here)
                self.route.append((here[0], here[1], found))
        else:
            self.route.append((here[0], here[1], found))
        if now - self._heat_at >= HEAT_EVERY:
            devices = self.drive.tracker.found(wait=False)
            if devices is None:
                return  # Keep the prior visible map while a spill owns the tracker.
            self._heat_at = now
            found = [d for d in devices if d.best is not None and d.best[1] is not None]
            self.heat = [(d.best[1], d.best[2], 1.0) for d in found]
            points = []
            for d in found:
                lat, lon = d.best[1], d.best[2]
                if d.kind == WIFI:
                    # An access point does not move: show where it most likely is, once that is known.
                    spot = self.locator.known((d.kind, d.mac))
                    if spot is not None and spot["fixed"] and spot["radius"] < 80:
                        lat, lon = spot["lat"], spot["lon"]
                points.append((lat, lon, d.kind, d.band or ""))
            self.points = points

    # Turn-by-turn
    def start_guidance(self, plan, roads=None, path=""):
        """Directions along a guidance.Plan. roads (a roads.RoadNetwork) finds the way back after leaving it."""
        from . import units
        from .guidance import Navigator
        from .speech import Voice
        if self.voice is None:
            self.voice = Voice(command=[] if self.demo else None)
        self.roads = roads
        self.nav = Navigator(plan, units.imperial(self.cfg, self.prefs),
                             reroute=self._reroute if roads is not None else None)
        self.nav_path = str(path or "")
        self.prefs.set("guiding", self.nav_path)
        if self.demo and hasattr(self.gps, "drive_along"):
            self.gps.drive_along(plan.points)
        return self.nav

    def keep_progress(self, forget=False):
        """Writes down what is driven of the plan on the Wardrive map, now: a drive stopped, or the app closes.
        forget: the drive was thrown away, and its networks with it, so what it drove of the plan is taken back, and
        of the plans on the map earlier in the drive (progress_kept)."""
        prog = self.progress
        try:
            if prog is not None:
                if prog.fed_by(self.route):
                    if forget:
                        prog.forget_drive()
                    else:
                        prog.feed(self.route)       # the last few seconds of it too
                prog.save(every=0)
            live = {p.file for p in ([prog] + prog.also if prog is not None else [])}
            for other in self.progress_kept if forget else ():
                if other.fed_by(self.route):
                    other.forget_drive(also=False)
                    if other.file not in live:      # (a plan on the map again, saved with other streets: not its)
                        other.save(every=0)
        except Exception:       # a full disk or a folder gone: the drive itself matters more
            pass

    def stop_guidance(self):
        self.nav = None
        self.nav_path = ""
        self.prefs.set("guiding", "")
        if self.demo and hasattr(self.gps, "drive_along"):
            self.gps.drive_along(None)

    def _guide(self, here, speed, track):
        nav = self.nav
        if nav is None:
            return
        nav.update(here[0], here[1], speed if isinstance(speed, (int, float)) else None,
                   track if isinstance(track, (int, float)) else self._heading)
        lines = nav.say()
        if nav.arrived and self._end_told is not nav:
            # Said with "the end of the plan" in one go: the voice only keeps the newest line waiting.
            self._end_told = nav
            more = ""
            if self.on_plan_end is not None:
                try:
                    more = self.on_plan_end(nav)
                except Exception:
                    more = ""
            if more:
                lines.append(more)
        if lines and self.voice is not None:
            text = ". ".join(lines)          # said together: the start, and the first turn when it is close
            if self.prefs.get("voice", True):
                self.voice.say(text)
            else:
                self.voice.spoken.append(text)

    def _reroute(self, here, plan, along):
        """Finds, in the background, the way along the streets from here back to the plan a little ahead of where
        it was left, and hands it to the navigator."""
        nav, roads = self.nav, self.roads

        def work():
            from .guidance import point_at
            new = None
            try:
                join_at = min(plan.length, along + 60.0)
                target = point_at(plan.points, plan.dist, join_at)
                detour = roads.route(here, target)
                if detour is not None and len(detour[0]) >= 2:
                    new = plan.spliced(detour, join_at)
            except Exception:
                new = None
            self.later(lambda: nav.rerouted(new) if self.nav is nav else None)

        threading.Thread(target=work, daemon=True, name="reroute").start()

    def place_at(self, when):
        """Where you were at a moment of the last minute: between the two fixes around it."""
        trail = self._trail
        if not trail:
            return None
        if when >= trail[-1][0]:
            return trail[-1][1:]
        for (t0, a0, b0), (t1, a1, b1) in zip(reversed(list(trail)[:-1]), reversed(trail)):
            if t0 <= when <= t1:
                k = (when - t0) / (t1 - t0) if t1 > t0 else 1.0
                return a0 + (a1 - a0) * k, b0 + (b1 - b0) * k
        return trail[0][1:]

    def _feed_locator(self, here):
        """Every device heard in the last moments gives a reading where you were when it was heard."""
        wall = time.time()
        if self.wardriving:
            for d in self.drive.tracker.recent(3000, wait=False) or ():
                if wall - d.last_seen > 2.5:
                    break
                at = self.place_at(d.last_seen) or here
                self.locator.add((d.kind, d.mac), d.kind, at[0], at[1], d.rssi, d.last_seen)
        if self.recon_running:
            heard = getattr(self.recon, "heard_since", None)
            if heard is not None:
                fresh = heard(wall - 2.5)
            else:
                fresh = [(d["transport"], d["address"], d.get("rssi"), d["last_seen"])
                         for d in self.recon.device_list(show_all=True) if wall - d["last_seen"] <= 2.5]
            for transport, address, rssi, seen in fresh:
                at = self.place_at(seen) or here
                self.locator.add((transport, address), transport, at[0], at[1], rssi, seen)

    def where(self, key, urgent=False):
        """The estimated place of a device, with its bearing and distance from here: None until heard."""
        spot = self.locator.locate(key, urgent)
        if spot is None:
            return None
        fix = self.gps_fix()
        if fix.get("valid"):
            here = (fix["latitude"], fix["longitude"])
            spot = dict(spot)
            spot["bearing"], spot["distance"] = bearing_distance(here, (spot["lat"], spot["lon"]))
            if spot.get("sides"):
                spot["sides"] = [dict(side, **dict(zip(("bearing", "distance"),
                                                       bearing_distance(here, (side["lat"], side["lon"])))))
                                 for side in spot["sides"]]
        return spot

    def signal(self, key, rssi=None):
        """The signal of a device steadied over its last readings: the middle of the last five."""
        recent = self.locator.recent(key)
        if rssi is not None and not recent:
            recent = [rssi]
        if not recent:
            return None
        recent.sort()
        return recent[len(recent) // 2]

    # Aircraft: the engine's viewer, which shares the wardrive's receiver or runs rtl_adsb itself
    def sky_open(self, for_drive=None):
        """Open the aircraft viewer. for_drive: opened by the wardrive so its map shows the planes; it rides on that
        wardrive's receiver only, and closes with it. Opened from the Aircraft page, it stays open after the drive."""
        if self.sky is None:
            if self.demo:
                self.sky = DemoSky(self.gps)
            else:
                if for_drive is not None:
                    # Never its own rtl_adsb: the stick stays with the wardrive's receiver, which logs the planes.
                    reads = lambda: for_drive
                else:
                    reads = lambda: self.drive if self.wardriving else None
                self.sky = hackrf_aircraft.viewer(self.root, self.gps, self.prefs, drive=reads, diy=True)
            self.sky.start()
            self.sky_by_drive = for_drive
        elif for_drive is None:
            self.sky_by_drive = None    # asked for on the Aircraft page: it stays after the drive
        return self.sky

    SDR_DEFAULTS = 1

    def _sdr_defaults(self):
        """Once per install: aircraft are heard at the most gain. Left on the tuner's own (automatic), rtl_adsb
        hears a fraction of the planes, and many never send a position it can decode. A gain picked on the Stick
        tab after this stays as it is."""
        if (self.prefs.get("sdr_defaults", 0) or 0) >= self.SDR_DEFAULTS:
            return
        if sdrset.clean_gain(self.prefs.get("adsb_gain", "max")) == "auto":
            self.prefs.set("adsb_gain", "max")
        self.prefs.set("sdr_defaults", self.SDR_DEFAULTS)

    def _sky_to_log(self):
        """The viewer whose aircraft the RTL-SDR tab keeps itself: its own, never one a wardrive opened or one
        reading a wardrive's receiver (that wardrive logs them)."""
        sky = self.sky
        if sky is None or self.sky_by_drive is not None or not self.prefs.get("sky_log", True):
            return None
        if self.wardriving and getattr(self.drive, "aircraft", None) is not None:
            return None
        return sky

    def _resume_sky(self):
        """The RTL-SDR tab listened before the wardrive took the stick: it listens again, on its own stick, and its
        planes are saved for WDGWars and Wardrift again (AirLog). The receiver retries until the drive's lets go."""
        resume, self._sky_resume = self._sky_resume, False
        if resume and self.sky is None and not self.demo and self.cfg.get("adsb", "auto") is not False:
            try:
                self.sky_open()
            except Exception:
                from quartermaster import faults
                faults.note("Listening for aircraft again after the wardrive")

    def sky_close(self, by_user=False):
        sky, self.sky = self.sky, None
        if by_user:
            self._sky_resume = False
        if by_user and self.wardriving:
            self._sky_declined = self.drive     # not opened again for this drive's map
        self.sky_by_drive = None
        if sky is not None:
            threading.Thread(target=sky.stop, daemon=True, name="sky-stop").start()

    def _follow_drive_sky(self):
        """While a wardrive listens for aircraft, the viewer taps its receiver, so the planes fly across the Wardrive
        map with who they are. One stick does both, and the wardrive still logs every aircraft itself."""
        drive = self.drive if self.wardriving else None
        # The demo has a made-up sky of its own, to show what a stick brings.
        listening = drive is not None and (getattr(drive, "aircraft", None) is not None or self.demo)
        if listening and self.sky is None and self._sky_declined is not drive and \
                self.prefs.get("drive_aircraft", True):
            self.sky_open(for_drive=drive)
        elif self.sky_by_drive is not None and self.sky_by_drive is not drive:
            self.sky_close()

    def drive_sky(self, st):
        """(viewer or None, aircraft this drive logged or None, why not listening or ""): for the Wardrive map, from
        the wardrive's status."""
        st = st if self.wardriving else {}
        logged = st.get("aircraft")
        if self.demo and self.wardriving and self.sky is not None:
            logged = len(self.sky.seen)
        adsb_state = st.get("adsb") or {}
        why = ""
        if adsb_state and adsb_state.get("state") not in ("running", "system"):
            why = adsb_state.get("detail") or adsb_state.get("state", "")
        return self.sky, logged, why

    # Foxhunt
    def hunt_candidates(self, limit=600):
        """Everything heard lately that can be hunted, strongest first: Recon's devices, else the wardrive's."""
        now, found = time.time(), []
        if self.recon_running:
            for d in self.recon.device_list(show_all=True, sort="signal", histories=False)[:limit]:
                found.append({"key": (d["transport"], d["address"]), "name": d.get("name") or "",
                              "address": d["address"], "type": "Wi-Fi" if d["transport"] == "wifi" else "Bluetooth",
                              "label": d.get("label") or "", "rssi": d.get("rssi"), "age": now - d["last_seen"],
                              "band": "", "kind": d["transport"]})
        elif self.wardriving:
            limit = min(max(0, limit), HUNT_LIMIT)
            tracker = self.drive.tracker
            self._display_tracker(tracker)
            devices = tracker.recent(limit, wait=False)
            if devices is None:
                saved = self._hunt_rows
                return [dict(row, age=row["age"] + max(0, now - saved[1]))
                        for row in saved[2]] if saved is not None and saved[0] == limit else []
            for d in devices:
                found.append({"key": (d.kind, d.mac), "name": d.name or "", "address": d.mac,
                              "type": KIND_NAMES.get(d.kind, d.kind), "label": "", "rssi": d.rssi,
                              "age": now - d.last_seen, "band": d.band or "", "kind": d.kind})
            found.sort(key=lambda d: d["rssi"] if d["rssi"] is not None else -999, reverse=True)
            self._hunt_rows = limit, now, tuple(dict(row) for row in found)
        return found

    def hunt_reading(self, key):
        """(signal, seconds since heard) of the hunted device, or (None, None)."""
        if self.recon_running:
            d = self.recon.device(*key)
            if d is not None:
                return d.get("rssi"), time.time() - d["last_seen"]
        if self.wardriving:
            tracker = self.drive.tracker
            self._display_tracker(tracker)
            if tracker.lock.acquire(blocking=False):
                try:
                    d = tracker.devices.get(key)
                    if d is not None:
                        return d.rssi, time.time() - d.last_seen
                finally:
                    tracker.lock.release()
            elif self._hunt_rows is not None:
                for row in self._hunt_rows[2]:
                    if row["key"] == key:
                        return row["rssi"], row["age"] + max(0, time.time() - self._hunt_rows[1])
        return None, None

    def heading(self):
        """Which way you face: the GPS course while you move. Standing still, the course is noise, so the last one
        from moving is kept; None until you have moved."""
        fix = self.gps_fix()
        track, speed = fix.get("track"), fix.get("speed")
        if isinstance(track, (int, float)) and isinstance(speed, (int, float)) and speed >= MOVING_MPS:
            return float(track)
        return self._heading

    def route_heat(self):
        """The route with each point's share of finds, 0 to 1, smoothed over its neighbours (two each side).

        Asked for every second. Only the last few points of a route change, so after hours of driving (tens of
        thousands of points) only those are worked out again, unless the busiest stretch moved."""
        route = self.route
        if not route:
            self._route_heat = None
            return []
        n = len(route)
        held = getattr(self, "_route_heat", None)
        if held is not None and held["route"] is route and n >= held["n"] >= 8:
            # Points before n_old - 3 keep their neighbours and their counts: their smoothed values stand.
            keep = held["n"] - 3
            smooth = held["smooth"][:keep]
            counts = [c for _, _, c in route[max(0, keep - 2):]]
            base = max(0, keep - 2)
            for i in range(keep, n):
                window = counts[max(0, i - 2) - base:i + 3 - base]
                smooth.append(sum(window) / len(window))
            top = max(held["top_head"], max(smooth[max(0, keep - 2):], default=0.0)) or 1.0
            if top == held["top"]:
                out = held["out"][:keep]
                out.extend((lat, lon, v / top) for (lat, lon, _), v in zip(route[keep:], smooth[keep:]))
                head = max(held["top_head"], max(smooth[max(0, held["n"] - 5):max(0, n - 5)], default=0.0))
                self._route_heat = {"route": route, "n": n, "smooth": smooth, "top": top, "out": out,
                                    "top_head": head}
                return out
        import numpy as np
        counts = np.fromiter((c for _, _, c in route), dtype=np.float64, count=n)
        sums = np.concatenate(([0.0], np.cumsum(counts)))
        index = np.arange(n)
        lo, hi = np.maximum(0, index - 2), np.minimum(n, index + 3)
        smooth = ((sums[hi] - sums[lo]) / (hi - lo)).tolist()
        top = max(smooth) or 1.0
        out = [(lat, lon, v / top) for (lat, lon, _), v in zip(route, smooth)]
        # The highest value among the points that can no longer change, for the next call.
        head = max(smooth[:max(0, n - 5)], default=0.0)
        self._route_heat = {"route": route, "n": n, "smooth": smooth, "top": top, "out": out, "top_head": head}
        return out

    def live(self, kinds=None, limit=LIVE_LIMIT):
        if self.drive is None:
            self._live_source = None
            self._live_rows.clear()
            self._hunt_rows = None
            return []
        tracker = self.drive.tracker
        self._display_tracker(tracker)
        limit = min(max(0, limit), LIVE_LIMIT)
        kinds = None if kinds is None else frozenset(kinds)
        key = limit, kinds
        now = time.time() if not self.demo else self.drive.clock()
        devices = tracker.recent(limit, kinds, wait=False)
        if devices is None:
            return [dict(row, age=max(0, now - row["last"]), since=max(0, now - row["first"]))
                    for row in self._live_rows.get(key, ())]
        rows = [device_row(d, now) for d in devices]
        self._live_rows[key] = tuple(dict(row) for row in rows)
        self._live_rows.move_to_end(key)
        while len(self._live_rows) > LIVE_CACHE_QUERIES:
            self._live_rows.popitem(last=False)
        return rows

    def heard_marks(self):
        """The bookmarked signals heard on the drive or the Recon session that runs:
        {(protocol, address): {"rssi", "sightings", "first", "last", "age", "lat", "lon"}}, times as epoch seconds."""
        keys, wall = self.marks.items, time.time()
        if not keys:
            return {}
        out = {}
        if self.wardriving:
            tracker = self.drive.tracker
            if not tracker.lock.acquire(blocking=False):
                return {k: dict(v, age=max(0, wall - v["last"])) for k, v in self._marks_heard.items() if k in keys}
            try:
                now = time.time() if not self.demo else self.drive.clock()
                rows = {key: device_row(d, now) for key in keys if (d := tracker.devices.get(key)) is not None}
            finally:
                tracker.lock.release()
            for key, row in rows.items():
                out[key] = {"rssi": row["rssi"], "sightings": row["sightings"], "first": wall - row["since"],
                            "last": wall - row["age"], "age": row["age"], "lat": row["lat"], "lon": row["lon"]}
        elif self.recon_running:
            now = self.recon.clock()
            with self.recon.lock:
                rows = {key: (d["first_seen"], d["last_seen"], d.get("rssi"), d.get("count", 0)) for key in keys
                        if (d := self.recon.devices.get((key[0].lower(), key[1]))) is not None}
            for key, (first, last, rssi, count) in rows.items():
                out[key] = {"rssi": rssi, "sightings": count, "first": wall - max(0, now - first),
                            "last": wall - max(0, now - last), "age": max(0, now - last), "lat": None, "lon": None}
        self._marks_heard = out
        return out

    def listening_session(self):
        """The number of the drive or Recon session heard_marks reads from, or None."""
        return self.session if self.wardriving or self.recon_running else None

    def _display_tracker(self, tracker):
        """Display snapshots contain bounded row copies, never retained tracker devices."""
        if self._live_source is None or self._live_source() is not tracker:
            self._live_source = weakref.ref(tracker)
            self._live_rows.clear()
            self._hunt_rows = None

    def drive_banner(self):
        watch = self.drive.watch if self.wardriving else None
        return watch.banner() if watch is not None else None

    def drive_alerts(self):
        watch = self.drive.watch if self.drive is not None else None
        return watch.alert_list() if watch is not None else []

    # Kismet-style extras: your own networks, and sub-GHz sensors
    def my_networks(self):
        return list(self.prefs.get("my_networks", []))

    def set_my_networks(self, entries):
        saved = self.prefs.set("my_networks", list(entries))
        watch = self.drive.watch if self.drive is not None else None
        if hasattr(watch, "set_networks"):
            watch.set_networks(entries)
        return saved

    # Listen: hear the radio with a free RTL-SDR stick
    def listening(self):
        return self.listener is not None and self.listener.state == "running"

    def aircraft_on_stick(self):
        """Whether the first stick is listening for aircraft now: a wardrive's receiver, or the Aircraft page's own."""
        if hackrf_aircraft.enabled(self.prefs):
            return False
        if self.wardriving and getattr(self.drive, "aircraft", None) is not None and not self.demo:
            return True
        sky = self.sky
        if sky is None or self.demo:
            return False
        try:
            st = sky.status()
        except Exception:
            return True
        return not st.get("shared") and st.get("state") in ("running", "system")

    def start_listen(self, freqs, mode="am", squelch=0, gain="auto", volume=70):
        """Listen on freqs (rtl_fm -f values, from listen.parse_freqs). Returns "" when it started, or words saying
        why not. Listening again while listening retunes: the stick is handed straight over. With every stick
        busy, what gives way first stops for it (sdrtools.claim); a wardrive's sticks are never taken."""
        from . import listen
        old, self.listener = self.listener, None
        if old is not None:
            old.stop()          # here and now: the stick must be free before rtl_fm opens it again
        sdrset.load(self.prefs)
        notes = len(self.stick_notes)
        kwargs = sdrtools.hooks(self, demo_launcher=listen.demo_launcher())
        if not self.demo and self.prefs.get("listen_receiver", "auto") != "auto":
            return self._listen_hackrf(freqs, mode, gain, volume, kwargs)
        want, why = sdrtools.stick_for(self, freqs)
        index = None
        if not why:
            index, why = sdrtools.claim(self, sdrtools.RADIO, want=want, ready=sdrtools.ready(listen, kwargs))
        if index is None:
            self.listen_note = why
            return why
        # What stopped for it is said under the frequency too, not only in the toast.
        self.listen_note = self.stick_notes[-1] if len(self.stick_notes) > notes else ""
        listener = listen.Listener(index, freqs, mode, squelch, gain, volume, ppm=sdrset.ppm(),
                                   bias=sdrtools.bias_on(self, listen.BINARY),
                                   model=sdrtools.stick_model(self, index), **kwargs)
        if not listener.start():
            self.listen_note = listener.error
            return listener.error
        self.listener = listener
        return ""

    def _listen_hackrf(self, freqs, mode, gain, volume, kwargs):
        """Radio with the HackRF chosen on its page. It needs no RTL-SDR stick, so nothing gives way for it but
        the Aircraft tab, when that listens with a HackRF of its own."""
        from . import hackrf_listen
        serial = hackrf_listen.chosen(self.prefs)
        device = hackrf_listen.find(serial) if serial else None
        if device is None:
            self.listen_note = hackrf_listen.GONE
            return self.listen_note
        self.listen_note = ""
        if self.sky is not None and not self.wardriving and getattr(self.sky, "source", "") == "hackrf":
            sdrtools.stop_viewer(self)
            sdrtools.note(self, "Aircraft stopped: Radio has the HackRF now.")
        listener = hackrf_listen.Listener(serial, freqs, mode, gain, volume, country=self.cfg.get("country", ""),
                                          pro=hackrf_listen.is_pro(device), prefix=adsb.calm(None), **kwargs)
        if not listener.start():
            self.listen_note = listener.error
            return listener.error
        self.listener = listener
        return ""

    def stop_listen(self):
        listener, self.listener = self.listener, None
        if listener is not None:
            threading.Thread(target=listener.stop, daemon=True, name="listen-stop").start()
            return True
        return False

    # Spectrum, the stick's own check and the settings every RTL-SDR tool shares. The rules of who gets a stick
    # live in sdrtools.py; these only open the door.
    def scanning_spectrum(self):
        return self.spectrum is not None and self.spectrum.state == "running"

    def start_spectrum(self, lo_hz, hi_hz, gain="auto", band="custom", **hooks):
        """Scan a band with rtl_power. Returns "" when it started, or words saying why not."""
        return sdrtools.start_spectrum(self, lo_hz, hi_hz, gain, band, **hooks)

    def stop_spectrum(self):
        return sdrtools.stop_spectrum(self)

    def receiving(self):
        return sdrtools.receiving(self)

    def start_receiver(self, center, rate, gain="auto", **more):
        """Start the live receiver of the Waterfall tab. Returns "" when it started, or words saying why not."""
        return sdrtools.start_receiver(self, center, rate, gain, **more)

    def stop_receiver(self, wait=False):
        return sdrtools.stop_receiver(self, wait)

    def check_stick(self, index=0, measure=False, **hooks):
        """Check a stick with rtl_test, or measure its frequency error. Returns "" when it started, or why not."""
        return sdrtools.start_job(self, index, measure, **hooks)

    def stop_stick_job(self):
        return sdrtools.stop_job(self)

    def set_sdr(self, key, value):
        """A setting of the Stick tab (sdr_ppm, adsb_gain, sdr_bias_tee): saved, and used by every tool from the
        next time it starts."""
        if key in hackrf_aircraft.SETTINGS:
            if self.wardriving or self.sky is not None:
                sdrtools.note(self, "Stop Aircraft and the wardrive before changing the aircraft receiver.")
                return False
            if key == "adsb_source":
                if value not in ("auto", "hackrf", "adsbee") or value == "hackrf" and not hackrf_aircraft.LINUX:
                    return False
            elif value:
                try:
                    value = (hackrf_aircraft.adsbee_aircraft.adsbee.serial_number(value)
                             if key == "adsb_adsbee_serial" else hackrf_aircraft.hackrf.serial_number(value))
                except ValueError:
                    return False
        saved = self.prefs.set(key, value)
        sdrset.load(self.prefs)
        if key == "sdr_ppm" and self.receiving():
            self.receiver.set_ppm(sdrset.ppm())     # the one tool that can change it while it runs
        return saved

    def take_stick_notes(self):
        """Lines about sticks that changed hands since the last look, for the window to show. A scan whose stick
        was pulled is ended first, and is one of them."""
        sdrtools.watch(self)
        notes, self.stick_notes = self.stick_notes, []
        return notes

    def flock_ways(self):
        """Every way a Flock camera can be heard, and whether it can be now: [(way, on, words)]. They all run side
        by side from the same scans, so when one cannot (no Bluetooth, no spare adapter for Deep scan) the others
        still catch it, and none of them takes an adapter away from the wardrive."""
        from quartermaster import deepscan
        cfg, hw = self.cfg, self.hw
        adapters, bluetooth = list(hw.adapters or ()), list(hw.bluetooth or ())
        ways = []
        ways.append(("Wi-Fi", bool(adapters), "Camera setup networks (Flock-XXXXXX, named after their own "
                     "address) and Flock's own address block, in every scan" if adapters else
                     "No Wi-Fi adapter found"))
        if cfg.get("ble", True) is False:
            ways.append(("Bluetooth", False, "Bluetooth scan is off in Settings"))
        else:
            ways.append(("Bluetooth", bool(bluetooth), "Flock's batteries, by name, serial and service"
                         if bluetooth else "No Bluetooth adapter found"))
        if not cfg.get("deep_scan"):
            ways.append(("Deep scan", False, "Off in Settings: turn it on to hear the probes a camera sends, which "
                                             "an ordinary scan cannot hear. Newer cameras send little else"))
        else:
            try:
                roles = deepscan.assign([a for a in adapters if isinstance(a, dict) and a.get("interface")],
                                        choice=cfg.get("deep_scan_adapter", "auto"))
            except Exception:
                roles = {"monitor": None, "unavailable": "Could not check the adapters"}
            spare = roles.get("monitor")
            ways.append(("Deep scan", spare is not None,
                         "%s listens for Flock probes on channels 1, 6 and 11" % (spare.get("label") or
                                                                                 spare.get("interface"))
                         if spare is not None else roles.get("unavailable") or "No spare adapter"))
        if getattr(self.nodes, "dragons", None):
            # A Dragon Detector on USB listens on a radio of its own: it hears probes with no spare adapter.
            ways.append(("Dragon Detector", True, "On USB: hears Flock probes on its own radio during a wardrive"))
        return ways

    def sensor_dongles(self):
        if self.demo:
            return [{"usb_id": "0bda:2838", "label": "RTL2838 (demo)", "port": "1-2"}] * 2
        if WINDOWS:
            from . import winrtl
            return winrtl.inventory()
        from quartermaster import hardware
        return hardware.rtl_sdr_dongles()

    def sensors_running(self):
        return self.sensor_listener is not None and self.sensor_listener.state == "running"

    def start_sensors(self, by_hand=False):
        """Start listening for sensors. Returns "" when it started, or words saying why not. by_hand: Listen was
        pressed on the Sensors tab, so it gets a stick as any tool you start does (sdrtools.claim). Started by a
        wardrive it only takes the stick that is its own, and never one another tool has."""
        if self.sensors_running():
            return ""
        if self.sensor_listener is not None:
            self.stop_sensors()         # one that stopped by itself: close its log before a new one starts
        sdrset.load(self.prefs)
        found = sdrtools.hooks(self, demo_launcher=sensors.demo_launcher(self.gps))
        if by_hand:
            index, why = sdrtools.claim(self, sdrtools.SENSORS, ready=sdrtools.ready(sensors, found))
        else:
            index, why = sensors.sdr_index(self.sensor_dongles(), self.cfg.get("adsb", "auto"))
            if index is not None and sdrtools.in_the_way(self, index):
                index, why = None, sdrtools.in_the_way(self, index)
        if index is None:
            self.sensor_note = why
            return why
        plan = sensors.plan_for(self.prefs.get("sensor_plan", "auto"), self.cfg.get("country"))
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        self.sensor_hub.log_path = self.root / "sensors" / ("sensors_%s.jsonl" % stamp)
        listener = sensors.Listener(self.sensor_hub, self.gps, index, plan, ppm=sdrset.ppm(),
                                    bias=sdrtools.bias_on(self, sensors.BINARY), **found)
        if not listener.start():
            self.sensor_note = listener.error
            self.sensor_hub.close()
            return listener.error
        self.sensor_listener = listener
        self.sensor_note = ""
        return ""

    def stop_sensors(self):
        listener, self.sensor_listener = self.sensor_listener, None
        self.sensor_by_drive = False
        if listener is not None:
            listener.stop()

    def sensor_status(self):
        listener = self.sensor_listener
        status = listener.status() if listener is not None else {"state": "idle", "error": "", "messages": 0,
                                                                 "sensors": len(self.sensor_hub.sensors)}
        if not status.get("error") and status["state"] != "running":
            status["error"] = self.sensor_note
        status["by_drive"] = self.sensor_by_drive
        return status

    def set_my_sensors(self, keys):
        keys = list(dict.fromkeys(keys))[-64:]
        self.sensor_hub.set_mine(keys)
        return self.prefs.set("my_sensors", keys)

    def _sensor_follow(self, follow):
        """From the sensor thread: a car seems to follow you. Drive Alerts takes it while you wardrive."""
        watch = self.drive.watch if self.wardriving else None
        if not hasattr(watch, "offer_follower"):
            return False        # shown on the Sensors page; offered again while it keeps following
        watch.offer_follower(follow)
        return True

    def export(self, paths, fmt, out_path):
        from . import exports
        return exports.export(paths, fmt, out_path, root=self.root)

    # Logs and uploads
    @staticmethod
    def _log_entries(folder, patterns):
        """One directory pass. Always check file metadata, even when the directory timestamp is unchanged."""
        entries = []
        try:
            with os.scandir(folder) as scan:
                for item in scan:
                    if not any(fnmatch(item.name, pattern) for pattern in patterns):
                        continue
                    try:
                        if item.is_file():
                            entries.append((folder / item.name, item.stat()))
                    except OSError:       # rotated or removed during the scan
                        continue
        except OSError:
            return []
        return sorted(entries, reverse=True)

    def log_files(self, imported=True):
        active, files = self.active_log(), []
        entries = self._log_entries(self.logs_dir, (wigle.LOG_GLOB, adsb.FILE_GLOB, mesh.FILE_GLOB, LORA_GLOB))
        local = set(unlocated.local_logs(self.logs_dir))
        entries += [item for item in self._log_entries(self.logs_dir, ("quartermaster_*.summary.csv",
                    "quartermaster_*.nofix*.csv")) if item[0] in local]
        entries.sort(reverse=True)
        writing = {active, self.active_log()}
        for path, stat in entries:
            kind = ("Aircraft" if adsb.is_aircraft(path) else "Mesh" if mesh.is_mesh(path) else
                    "LoRa packets" if path.name.endswith(".lora.jsonl") else
                    "Local Wi-Fi + BT" if unlocated.is_local(path) else "Wi-Fi + BT")
            local_active = self.drive is not None and getattr(self.drive, "active_local", lambda _: False)(path)
            files.append({"path": path, "name": path.name, "size": stat.st_size, "mtime": stat.st_mtime,
                          "stamp": (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino),
                          "active": path in writing or local_active, "kind": kind})
        if imported:
            files += self.imported_files()
        return files

    def imported_files(self):
        """Logs imported from other devices and other wardrivers (Logs › Import): kind Wi-Fi + BT, with
        "imported" holding what the index knows of each (format, device, drive, counts). Their time is when the
        drive started, so they sort among the app's own drives."""
        from . import importlogs
        index_path = importlogs.folder(self.root) / importlogs.INDEX
        try:
            stamp = index_path.stat().st_mtime_ns
        except OSError:
            stamp = None
        last, index = getattr(self, "_import_index", (None, None))
        if last != stamp or index is None:
            index = importlogs.about(self.root)
            self._import_index = (stamp, index)
        out = []
        patterns = ("*" + importlogs.SUFFIX, "*.wigle.csv")
        for path, stat in self._log_entries(index_path.parent, patterns):
            meta = index.get(path.name) or {"format": "WiGLE CSV"}
            out.append({"path": path, "name": path.name, "size": stat.st_size,
                        "mtime": meta.get("start") or stat.st_mtime, "active": False, "kind": "Wi-Fi + BT",
                        "imported": meta})
        return out

    def import_logs(self, paths, progress=None, cancel=None):
        """Logs from other devices into this computer's library (see importlogs). Returns an importlogs.Result."""
        from . import importlogs
        try:
            return importlogs.import_paths(paths, self.root, progress=progress, cancel=cancel)
        finally:
            # A multi-file attempt can have completed files before cancellation.
            # Visible history pages can refresh without rescanning on every tick.
            self.import_revision = getattr(self, "import_revision", 0) + 1
            self._import_index = (None, None)

    def upload_status(self):
        return self.uploader.status()

    def upload_indicator(self):
        """The header and Logs bar need no file counts until there is a configured site."""
        if not accounts.ready(self.accounts()):
            return {"keys": 0, "waiting": 0, "uploading": self.uploader.current is not None}
        return self.upload_status()

    def log_display(self, previous, files=None):
        """One read for the Logs table, its upload bar and the window's status chip."""
        result = list(self.uploader.display(self.log_files() if files is None else files, self.accounts(), previous))
        result[4] = dict(result[4])
        try:
            with os.scandir(self.logs_dir / ".recovery") as entries:
                result[4]["recovery_files"] = next(entries, None) is not None
        except OSError:
            result[4]["recovery_files"] = False
        return tuple(result)

    def upload_now(self, names=None, *, service=None):
        """Send these logs now (every log a site lacks, when names is None), even with Automatic upload off.
        Returns a ticket: uploader.served(ticket) once the pass that took it is over."""
        return self.uploader.send(names) if service is None else self.uploader.send(names, service=service)

    def accounts(self):
        return accounts.load()

    def save_keys(self, changes):
        accounts.update(changes)
        self.uploader.kick()

    def test_key(self, service, done):
        def work():
            try:
                outcome = uploads.test(service, accounts.load())
            except Exception as exc:  # shown to the user, never raised in the window
                outcome = uploads.Outcome(uploads.RETRY, str(exc))
            done(service, outcome)
        threading.Thread(target=work, daemon=True, name="key-test").start()


# Demo mode: the real engine fed by a made-up drive, to try the app with no radios, GPS or car.

DEMO_ADAPTERS = [
    {"interface": "wlan1", "phy": "phy1", "driver": "mt7921u", "external": True, "usb_id": "0e8d:7961",
     "label": "MT7921AU tri-band (demo)", "bands": ["2.4", "5", "6"], "band_label": "tri-band", "monitor": True},
    {"interface": "wlan0", "phy": "phy0", "driver": "iwlwifi", "external": False, "usb_id": "",
     "label": "Intel AX201 (demo)", "bands": ["2.4", "5"], "band_label": "dual-band", "monitor": False},
]
DEMO_START = (39.9612, -82.9988)
DEMO_NAMES = ["Starlight", "NETGEAR52", "xfinitywifi", "", "Lighthouse Guest", "TP-Link_6E", "eduroam", "HOME-4F2A",
              "DIRECT-roku-118", "Harbor Cafe", "ATT9xK2s", "Linksys00042", "Bluewave_5G", "Pixel_7731",
              "Flock-4A91C2", "SpectrumSetup-5D"]
DEMO_SECURITY = [("WPA2", "[WPA2-PSK-CCMP][ESS]"), ("WPA2", "[WPA2-PSK-CCMP][ESS]"), ("WPA3", "[RSN-SAE-CCMP][ESS]"),
                 ("OPEN", "[ESS]"), ("EAP", "[WPA2-EAP-CCMP][ESS]")]
DEMO_BLE = ["", "", "JBL Flip 6", "Galaxy Buds2", "Tile", "Apple Watch", "LE-Bose", "Fitbit Charge", "Axon Body 3",
            "", "Govee H6008"]


class DemoGps:
    """Drives a loop of city blocks at about 40 km/h."""

    def __init__(self, start=DEMO_START, speed=11.0, clock=time.monotonic):
        self.clock, self.speed, self.t0 = clock, speed, clock()
        lat, lon = start
        dlat, dlon = 0.0018, 0.0024
        self.path = [(lat, lon), (lat, lon + dlon), (lat + dlat, lon + dlon), (lat + dlat, lon + 2 * dlon),
                     (lat + 2 * dlat, lon + 2 * dlon), (lat + 2 * dlat, lon + dlon), (lat + 3 * dlat, lon + dlon),
                     (lat + 3 * dlat, lon), (lat + 2 * dlat, lon), (lat + 2 * dlat, lon - dlon),
                     (lat + dlat, lon - dlon), (lat + dlat, lon), (lat, lon)]
        self._blocks = list(self.path)
        self.legs = [distance_m(a, b) for a, b in zip(self.path, self.path[1:])]
        self.source = "Demo GPS"
        self.mode = "auto"

    def drive_along(self, points):
        """Drives a planned line instead of the blocks, to show guidance in the demo. None goes back."""
        self.path = list(points) if points and len(points) >= 2 else list(self._blocks)
        self.legs = [max(0.01, distance_m(a, b)) for a, b in zip(self.path, self.path[1:])]
        self.t0 = self.clock()

    def where(self):
        travelled = ((self.clock() - self.t0) * self.speed) % sum(self.legs)
        for (a, b), leg in zip(zip(self.path, self.path[1:]), self.legs):
            if travelled <= leg:
                k = travelled / leg
                return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k), bearing(a, b)
            travelled -= leg
        return self.path[0], 0.0

    def snapshot(self):
        (lat, lon), track = self.where()
        return {"valid": True, "status": "fix", "latitude": lat, "longitude": lon, "satellites": 11, "hdop": 0.9,
                "speed": self.speed, "track": track, "altMSL": 230.0, "age_seconds": 0.2, "source": self.source,
                "utc": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}


class DemoWorld:
    """Access points and Bluetooth devices placed along the streets. What is near the car is heard."""

    def __init__(self, gps, seed=11):
        rnd = random.Random(seed)
        self.gps = gps
        self.aps, self.ble = [], []
        lats = [p[0] for p in gps.path]
        lons = [p[1] for p in gps.path]
        for i in range(900):
            lat = rnd.uniform(min(lats) - 0.0006, max(lats) + 0.0006)
            lon = rnd.uniform(min(lons) - 0.0006, max(lons) + 0.0006)
            freq = rnd.choice([2412, 2437, 2462, 5180, 5745, 5500, 5220, 5955, 6135, 2437])
            security, caps = rnd.choice(DEMO_SECURITY)
            name = DEMO_NAMES[i % len(DEMO_NAMES)]
            if name.startswith("Flock") and i % 7:
                name = "HOME-%04X" % i
            self.aps.append({"bssid": "%02X:%02X:%02X:%02X:%02X:%02X" % (
                rnd.choice([0x3C, 0x74, 0xB0, 0xDC, 0x58]), rnd.randrange(256), rnd.randrange(256), i >> 8, i & 255,
                rnd.randrange(256)), "ssid": name, "frequency": freq, "security": security, "capabilities": caps,
                "at": (lat, lon), "power": rnd.uniform(-38, -22)})
        for i in range(260):
            lat = rnd.uniform(min(lats) - 0.0004, max(lats) + 0.0004)
            lon = rnd.uniform(min(lons) - 0.0004, max(lons) + 0.0004)
            self.ble.append({"address": "%02X:%02X:%02X:%02X:%02X:%02X" % (
                rnd.choice([0xC4, 0xF0, 0xD8, 0x4C, 0x00]), rnd.randrange(256), rnd.randrange(256), rnd.randrange(256),
                i >> 8, i & 255), "name": DEMO_BLE[i % len(DEMO_BLE)], "at": (lat, lon),
                "power": rnd.uniform(-50, -35), "address_type": rnd.choice([0, 1]), "classic": False,
                "manufacturer": {}})
        self._fleets = []

    def heard(self, items, reach):
        (lat, lon), _ = self.gps.where()
        found = []
        for item in items:
            d = distance_m((lat, lon), item["at"])
            if d < reach:
                rssi = int(item["power"] - 22 * math.log10(max(d, 1.0)) + random.uniform(-3, 3))
                if rssi > -95:
                    found.append((item, rssi))
        return found

    def fleet(self, adapters, sink, interval):
        fleet = DemoFleet(self, adapters, sink, interval)
        self._fleets.append(fleet)
        return fleet

    def stop(self):
        for fleet in self._fleets:
            fleet.stop()


class DemoPool:
    """The channels of the demo's radios, shared out as in a real drive by radios that only take their time."""

    def __init__(self, adapters):
        from quartermaster.radio.channel_conductor import Conductor, band
        self.conductor, self.slices = Conductor(), {adapter["interface"]: None for adapter in adapters}
        channels = (*range(2412, 2463, 5), *range(5180, 5321, 20), *range(5500, 5721, 20), *range(5745, 5826, 20),
                    *range(5955, 7116, 20))
        for adapter in adapters:
            self.conductor.set_radio(adapter["interface"], {
                f: {"passive": 5250 < f < 5730 or f > 5925} for f in channels
                if band(f) in adapter.get("bands", ())}, now=time.monotonic())

    def step(self):
        now = time.monotonic()
        for name, piece in self.slices.items():
            if piece is not None:
                took = 0.08 + len(piece.freqs) * (0.125 if piece.passive else 0.065)
                if now - piece.began < took:
                    continue
                self.conductor.done(piece, now, took)
            self.slices[name] = self.conductor.next(name, now)

    def status(self):
        return self.conductor.status(time.monotonic())


class DemoFleet:
    def __init__(self, world, adapters, sink, interval):
        from quartermaster.wifi import band_of, channel_of
        self.world, self.adapters, self.sink = world, adapters, sink
        self.band_of, self.channel_of = band_of, channel_of
        self.interval = max(1.5, interval or 0)
        self._stop = threading.Event()
        self._thread = None
        self.sweeps = 0
        self.pool = DemoPool(adapters)

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="demo-wifi")
        self._thread.start()

    def _run(self):
        due = time.monotonic() + self.interval
        while not self._stop.wait(0.1):
            self.pool.step()
            if time.monotonic() < due:
                continue
            due = time.monotonic() + self.interval
            nets = []
            for ap, rssi in self.world.heard(self.world.aps, 320):
                nets.append({"bssid": ap["bssid"], "ssid": ap["ssid"], "rssi": rssi, "frequency": ap["frequency"],
                             "channel": self.channel_of(ap["frequency"]), "band": self.band_of(ap["frequency"]),
                             "security": ap["security"], "capabilities": ap["capabilities"]})
            self.sweeps += 1
            if self.adapters:
                self.sink(nets, self.adapters[0])

    def stop(self):
        self._stop.set()

    def status(self):
        return [{"interface": a["interface"], "method": "demo", "sweeps": self.sweeps,
                 "sweep_seconds": self.interval, "error": "", "label": a.get("label", ""),
                 "bands": a.get("bands", [])} for a in self.adapters]


class DemoBle:
    def __init__(self, world):
        self.world = world

    def scan(self):
        time.sleep(0.2)
        return [dict({k: v for k, v in item.items() if k not in ("at", "power")}, rssi=rssi)
                for item, rssi in self.world.heard(self.world.ble, 120)]

    def close(self):
        pass


class DemoPlane:
    """Stands in for skyview.Seen."""

    def __init__(self, code, flight, lat, lon, heading, altitude, speed):
        self.hex, self.flight, self.squawk = code, flight, "1200"
        self.lat, self.lon, self.track, self.alt_baro, self.gs = lat, lon, heading, altitude, speed
        self.baro_rate, self.points, self.pos_time = 0, [], time.monotonic()
        self.category, self.rssi = "A3", -20.0
        self.last = self.first = self.pos_time
        self.messages, self.alt_geom, self.ias, self.tas, self.mag_heading = 0, None, None, None, None

    name = property(lambda self: self.flight)
    altitude = property(lambda self: self.alt_baro)
    heading = property(lambda self: self.track)
    rate = property(lambda self: self.baro_rate)


class DemoSky:
    """A few airliners crossing the demo town."""

    def __init__(self, gps):
        self.gps = gps
        lat, lon = DEMO_START
        rnd = random.Random(5)
        self.seen = {}
        # One of each kind the map colours: airliners, a Cessna, a business jet, a helicopter and a C-17.
        kinds = {"N172QM": "A1", "EJA512": "A2", "N911LH": "A7", "FDX3301": "A5", "RCH871": "A5"}
        for i, flight in enumerate(("DAL1432", "SWA2218", "N172QM", "UAL587", "EJA512", "N911LH", "FDX3301",
                                    "RCH871")):
            # The last one is a US Air Force C-17, in the military address block, to show how they stand out.
            code = "ae%04x" % rnd.randrange(1 << 16) if flight.startswith("RCH") else "a%05x" % rnd.randrange(1 << 20)
            self.seen[code] = DemoPlane(code, flight, lat + rnd.uniform(-0.25, 0.25), lon + rnd.uniform(-0.3, 0.3),
                                        rnd.uniform(0, 360), rnd.choice([3500, 11000, 24000, 36000, 41000, 1800]),
                                        rnd.uniform(120, 470))
            self.seen[code].category = kinds.get(flight, "A3")
        self._at = self._from = time.monotonic()

    def start(self):
        pass

    def stop(self):
        return ""

    def _move(self):
        now = time.monotonic()
        dt, self._at = now - self._at, now
        for plane in self.seen.values():
            metres = plane.gs * 0.514 * dt
            plane.lat += metres * math.cos(math.radians(plane.track)) / 111320.0
            plane.lon += metres * math.sin(math.radians(plane.track)) / (111320.0 * math.cos(math.radians(plane.lat)))
            plane.track = (plane.track + dt * (1.5 if plane.alt_baro < 5000 else 0.2)) % 360
            plane.points.append((now, plane.lat, plane.lon, plane.alt_baro))
            del plane.points[:-120]
            plane.pos_time = plane.last = now
            plane.messages += 1
            plane.alt_geom = plane.alt_baro + 175

    def status(self):
        return {"state": "running", "detail": "Demo sky", "aircraft": len(self.seen),
                "frames": int((time.monotonic() - self._from) * 11 * len(self.seen)),
                "listening": True, "shared": False, "capture": None}

    def planes(self, order="near", here=None):
        self._move()
        rows = []
        for plane in self.seen.values():
            km = angle = None
            if here is not None:
                b, d = bearing_distance(here, (plane.lat, plane.lon))
                km, angle = d / 1000.0, b
            rows.append((plane, km, angle))
        rows.sort(key=lambda r: r[1] if r[1] is not None else 1e9)
        return rows

    def track(self, code):
        plane = self.seen.get(code)
        return list(plane.points) if plane else []


def demo_root():
    return Path(tempfile.mkdtemp(prefix="qmdesk-demo-"))
