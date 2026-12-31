"""Sub-GHz sensors: tyre pressure sensors, weather stations, utility meters, doorbells and remotes, heard with
rtl_433 on an RTL-SDR stick, the way Kismet takes rtl_433 in as a data source (ideas only, none of its code).

Only listens. rtl_433 decodes what the sensors send by themselves, and this keeps one record per sensor with where
it was heard. The one alert it gives is a car that seems to follow you: every car's tyre sensors send their own
fixed number while it drives, so one heard again and again along your route, kilometres apart, is a car keeping
behind you. Your own car's sensors do that too, so they can be marked as yours once and never alert again.

The decoding is rtl_433's (GPL-2.0), run as a program of its own and read as JSON lines.
"""

from collections import OrderedDict, deque
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from . import distro

BINARY = "rtl_433"
INSTALL_HINT = ("rtl_433 is not installed. Install it with: " + distro.install("rtl-433") if distro.package("rtl-433")
                else "rtl_433 is not installed. This system has no package for it: build it from " + distro.RTL433_SOURCE)
LIMIT = 2000                 # sensors remembered at once
if os.name == "nt":
    from .windows_tools import missing as missing_tool
    INSTALL_HINT = missing_tool("rtl_433")
PLACE_STEP_M = 150.0         # a new place for a sensor once you have moved this far
PLACES = 64                  # places kept per sensor
LOG_EVERY = 20.0             # seconds between log lines of one sensor whose readings do not change
HOP_SECONDS = 30             # rtl_433 hops between the frequencies of a plan this often

# A car that follows you: its tyre sensor heard in this many places, this far apart, over this long.
FOLLOW_PLACES, FOLLOW_SPAN_M, FOLLOW_SECONDS = 4, 2000.0, 600.0
FOLLOW_GAP = 420.0           # ... heard without a break longer than this: a car behind you is heard all along
FOLLOW_RETRY = 30.0          # seconds before an alert nobody could take (no wardrive) is offered again
SAME_CAR_SECONDS = 4.0       # sensors heard within this of each other belong to one car ...
SAME_CAR_SHARE = 0.6         # ... when this share of their sightings line up

# The frequencies to listen on, by where you are: tyre sensors use 315 MHz in the Americas and Japan, 433.92 MHz
# almost everywhere else; weather stations and meters add 433.92, 868 or 915 MHz.
PLANS = {"315": ("315M", "433.92M"), "433": ("433.92M", "868M"), "915": ("433.92M", "915M")}
PLAN_315 = {"US", "CA", "MX", "PR", "JP", "KR", "TW", "PH", "BR", "AR", "CL", "CO", "PE", "VE", "EC", "DO", "GT",
            "CR", "PA"}
PLAN_915 = {"AU", "NZ"}
PLAN_NAMES = {"auto": "Auto, from your country", "315": "315 and 433.92 MHz (Americas, Japan)",
              "433": "433.92 and 868 MHz (Europe, Africa, most of Asia)", "915": "433.92 and 915 MHz (Australia, NZ)"}

TYRE, WEATHER, METER, SECURITY, REMOTE, CAR_KEY, OTHER = ("Tyre sensor", "Weather sensor", "Utility meter",
                                                         "Security sensor", "Doorbell or remote", "Car key",
                                                         "Sensor")
READINGS = (("pressure_kPa", "%.0f kPa"), ("pressure_PSI", "%.1f psi"), ("pressure_bar", "%.2f bar"),
            ("temperature_C", "%.1f °C"), ("temperature_F", "%.1f °F"), ("humidity", "%.0f%%"),
            ("wind_avg_km_h", "wind %.0f km/h"), ("wind_avg_m_s", "wind %.1f m/s"), ("rain_mm", "rain %.1f mm"),
            ("consumption_data", "meter %s"), ("consumption", "meter %s"), ("battery_ok", None), ("state", "%s"),
            ("event", "%s"), ("cmd", "button %s"), ("button", "button %s"))


def plan_for(choice, country):
    if choice in PLANS:
        return choice
    country = str(country or "").upper()
    return "315" if country in PLAN_315 else "915" if country in PLAN_915 else "433"


def kind_of(message):
    """What a decoded message comes from, from rtl_433's model, type and fields."""
    model = str(message.get("model") or "")
    low = model.lower()
    kind = str(message.get("type") or "").upper()
    if kind == "TPMS" or "tpms" in low:
        return TYRE
    if any(word in low for word in ("ert-scm", "ert-idm", "scm", "idm", "meter", "neptune", "ampy", "itron")) or \
            any(k in message for k in ("consumption_data", "consumption")):
        return METER
    if any(word in low for word in ("keyfob", "car-remote", "car remote", "honda-keyfob", "keeloq")):
        return CAR_KEY
    if any(word in low for word in ("doorbell", "activlink", "chime", "remote", "button", "switch", "garage",
                                    "gate")):
        return REMOTE
    if any(word in low for word in ("door", "window", "contact", "motion", "pir", "smoke", "alarm", "security",
                                    "water-leak", "leak", "glass", "simplisafe", "honeywell", "dsc", "visonic",
                                    "interlogix", "ge-")):
        return SECURITY
    if any(k in message for k in ("temperature_C", "temperature_F", "humidity", "wind_avg_km_h", "wind_avg_m_s",
                                  "rain_mm", "pressure_hPa")):
        return WEATHER
    return OTHER


def sensor_key(message):
    """What tells one sensor from another: its model, its id and its channel. None when it sends no id."""
    model = str(message.get("model") or "").strip()
    ident = message.get("id")
    if ident is None:
        ident = message.get("device") if message.get("device") is not None else message.get("serial")
    if not model or ident in (None, ""):
        return None
    channel = message.get("channel")
    return "%s/%s%s" % (model[:40], str(ident)[:24], "" if channel in (None, "") else "/%s" % str(channel)[:8])


def reading(message):
    """A short line of what the sensor said: pressure, temperature, a button."""
    parts = []
    for field, fmt in READINGS:
        value = message.get(field)
        if value in (None, "") or fmt is None:
            continue
        try:
            parts.append(fmt % value)
        except (TypeError, ValueError):
            parts.append("%s" % value)
        if len(parts) >= 3:
            break
    if message.get("battery_ok") in (0, "0", False):
        parts.append("battery low")
    return ", ".join(parts)


def distance_m(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def _level(message):
    for field in ("rssi", "snr"):
        value = message.get(field)
        if isinstance(value, (int, float)) and math.isfinite(value):
            return round(float(value), 1)
    return None


class Sensor:
    __slots__ = ("key", "model", "ident", "kind", "first", "last", "count", "reading", "level", "best", "places",
                 "times", "freq", "logged_at", "logged_reading", "followed", "alerted", "tried_at", "stretch")

    def __init__(self, key, message, kind, now):
        self.key, self.kind = key, kind
        self.model = str(message.get("model") or "")
        self.ident = str(message.get("id", message.get("device", message.get("serial", ""))))
        self.first = self.last = now
        self.count = 0
        self.reading = ""
        self.level = self.best = None
        self.places = []           # [(lat, lon, time)], one per PLACE_STEP_M of your route
        self.times = deque(maxlen=64)
        self.freq = None
        self.logged_at = None
        self.logged_reading = None
        self.followed = False      # it seemed to follow you: shown red on the Sensors page
        self.alerted = False       # its Car following you? alert reached Drive Alerts
        self.tried_at = None
        self.stretch = now         # when the latest unbroken stretch of hearing it began

    def spread(self, places=None):
        places = self.places if places is None else places
        if len(places) < 2:
            return 0.0
        first = places[0][:2]
        return max(distance_m(first, p[:2]) for p in places)

    def run(self):
        """The places of the latest unbroken stretch it was heard, with no silence longer than FOLLOW_GAP. A car
        heard this morning and again tonight is two stretches, not one car that followed you all day."""
        return [p for p in self.places if p[2] >= self.stretch]

    def row(self, now, mine=()):
        return {"key": self.key, "kind": self.kind, "model": self.model, "id": self.ident, "reading": self.reading,
                "level": self.level, "best": self.best, "count": self.count, "first": self.first, "last": self.last,
                "age": max(0.0, now - self.last), "places": len(self.places), "spread": self.spread(),
                "freq": self.freq, "mine": self.key in mine, "followed": self.followed,
                "lat": self.places[-1][0] if self.places else None,
                "lon": self.places[-1][1] if self.places else None}


class SensorHub:
    """Every sensor heard, where it was heard, and whether a car seems to follow you. Thread safe."""

    def __init__(self, mine=(), on_follow=None, log_path=None, clock=time.time):
        self.sensors = OrderedDict()
        self.mine = set(mine)
        self.on_follow = on_follow
        self.log_path = Path(log_path) if log_path else None
        self.clock = clock
        self.messages = 0
        self.errors = 0
        self._log = None
        self._lock = threading.Lock()

    def set_mine(self, keys):
        with self._lock:
            self.mine = set(keys)

    def feed(self, message, fix=None, now=None):
        """One decoded message from rtl_433, with the GPS fix of the moment. Returns the sensor, or None."""
        if not isinstance(message, dict):
            return None
        key = sensor_key(message)
        if key is None:
            return None
        now = self.clock() if now is None else now
        kind = kind_of(message)
        follow = None
        with self._lock:
            self.messages += 1
            sensor = self.sensors.get(key)
            if sensor is None:
                sensor = self.sensors[key] = Sensor(key, message, kind, now)
                while len(self.sensors) > LIMIT:
                    self.sensors.popitem(last=False)
            else:
                self.sensors.move_to_end(key)
            if now - sensor.last > FOLLOW_GAP:
                sensor.stretch = now
            sensor.count += 1
            sensor.last = now
            sensor.times.append(now)
            sensor.reading = reading(message) or sensor.reading
            sensor.level = _level(message)
            if sensor.level is not None and (sensor.best is None or sensor.level > sensor.best):
                sensor.best = sensor.level
            if isinstance(message.get("freq"), (int, float)):
                sensor.freq = round(float(message["freq"]), 2)
            here = None
            if fix and fix.get("valid") and isinstance(fix.get("latitude"), (int, float)):
                here = (fix["latitude"], fix["longitude"])
                if not sensor.places or sensor.places[-1][2] < sensor.stretch or \
                        distance_m(sensor.places[-1][:2], here) >= PLACE_STEP_M:
                    sensor.places.append((here[0], here[1], now))
                    del sensor.places[:-PLACES]
            if sensor.kind == TYRE and not sensor.alerted and key not in self.mine and \
                    (sensor.tried_at is None or now - sensor.tried_at >= FOLLOW_RETRY):
                follow = self._following(sensor, now)
            log = sensor.logged_at is None or now - sensor.logged_at >= LOG_EVERY or \
                sensor.reading != sensor.logged_reading
            if log:
                sensor.logged_at, sensor.logged_reading = now, sensor.reading
        if log:
            self._write(message, key, kind, here, now)
        if follow is not None:
            delivered = False
            if self.on_follow is not None:
                try:
                    delivered = self.on_follow({k: v for k, v in follow.items() if k != "members"}) is not False
                except Exception:
                    delivered = False
            if delivered:
                with self._lock:
                    for member in follow["members"]:
                        member.alerted = True
        return sensor

    def _following(self, sensor, now):
        """A tyre sensor heard along your route like a car behind you. Called with the lock held. The car's
        sensors are shown as following you at once; the alert is offered again later if nobody took it."""
        places = sensor.run()
        if len(places) < FOLLOW_PLACES or places[-1][2] - places[0][2] < FOLLOW_SECONDS:
            return None
        spread = sensor.spread(places)
        if spread < FOLLOW_SPAN_M:
            return None
        car = [sensor]
        for other in self.sensors.values():
            if other is sensor or other.kind != TYRE:
                continue
            if _same_car(sensor, other):
                if other.alerted or other.key in self.mine:
                    sensor.alerted = other.alerted       # this car is alerted already, or is yours
                    sensor.followed = sensor.followed or other.alerted
                    return None
                car.append(other)
        for member in car:
            member.followed = True
            member.tried_at = now
        minutes = (places[-1][2] - places[0][2]) / 60.0
        return {"key": sensor.key, "model": sensor.model, "id": sensor.ident, "sensors": [s.key for s in car],
                "members": car,
                "places": len(places), "spread": spread, "minutes": minutes, "level": sensor.level,
                "evidence": "%s tyre sensor %s heard in %d places over %.1f km and %d min%s" % (
                    sensor.model, sensor.ident, len(places), spread / 1000.0, round(minutes),
                    "; %d sensors of one car" % len(car) if len(car) > 1 else "")}

    def rows(self, now=None, kinds=None):
        now = self.clock() if now is None else now
        with self._lock:
            out = [s.row(now, self.mine) for s in self.sensors.values() if kinds is None or s.kind in kinds]
        out.sort(key=lambda r: r["last"], reverse=True)
        return out

    def counts(self):
        with self._lock:
            found = {}
            for s in self.sensors.values():
                found[s.kind] = found.get(s.kind, 0) + 1
            return found

    def recent_tyres(self, seconds=180.0, now=None):
        """The tyre sensors heard in the last few minutes, strongest first: the likeliest to be your own car's."""
        now = self.clock() if now is None else now
        with self._lock:
            found = [s for s in self.sensors.values() if s.kind == TYRE and now - s.last <= seconds]
        found.sort(key=lambda s: (s.best is None, -(s.best or 0.0)))
        return [s.key for s in found]

    def _write(self, message, key, kind, here, now):
        if self.log_path is None:
            return
        record = {"time": now, "key": key, "kind": kind}
        record.update((k, v) for k, v in message.items() if k not in ("time",) and _plain(v))
        if here is not None:
            record["latitude"], record["longitude"] = here
        try:
            with self._lock:
                if self._log is None:
                    self.log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    fd = os.open(str(self.log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                    self._log = os.fdopen(fd, "a", encoding="utf-8")
                self._log.write(json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n")
                self._log.flush()
        except (OSError, ValueError, TypeError):
            self.errors += 1

    def close(self):
        with self._lock:
            if self._log is not None:
                try:
                    self._log.close()
                except OSError:
                    pass
                self._log = None


def _plain(value):
    return value is None or isinstance(value, (str, int, bool)) or isinstance(value, float) and math.isfinite(value)


def _same_car(one, other):
    """Two tyre sensors heard at the same moments: one car's wheels."""
    if len(one.times) < 3 or len(other.times) < 3:
        return False
    theirs = sorted(other.times)
    lined = 0
    for t in one.times:
        if any(abs(t - u) <= SAME_CAR_SECONDS for u in theirs):
            lined += 1
    return lined >= SAME_CAR_SHARE * len(one.times)


def sdr_index(dongles, adsb):
    """Which RTL-SDR stick rtl_433 may use: (index, "") or (None, why not). Aircraft take the first stick while
    they are on or on Auto, so sensors take the second; with one stick, only when Aircraft are off."""
    count = len(dongles)
    if count == 0:
        return None, "Plug in an RTL-SDR stick to hear sensors."
    if count >= 2:
        return 1, ""
    if adsb is False:
        return 0, ""
    return None, "The only RTL-SDR stick listens for aircraft. Turn Aircraft off in Settings, or plug in a second stick."


def command(index, plan, binary=BINARY, ppm=0, bias=False):
    """The rtl_433 command line. ppm: the stick's frequency error; bias: switch the bias tee on (only for an
    rtl_433 whose help lists the biastee setting)."""
    args = [binary, "-d", str(index), "-F", "json", "-M", "level", "-M", "time:unix", "-M", "protocol"]
    if ppm:
        args += ["-p", str(int(ppm))]
    if bias:
        args += ["-t", "biastee=1"]
    freqs = PLANS[plan]
    for freq in freqs:
        args += ["-f", freq]
    if len(freqs) > 1:
        args += ["-H", str(HOP_SECONDS)]
    return args


def lacks(which=shutil.which):
    """What is missing before this can start, in words that say how to install it, or ""."""
    return "" if which(BINARY) else INSTALL_HINT


class Listener:
    """Runs rtl_433 and feeds what it decodes to a SensorHub, with the GPS fix of each moment."""

    def __init__(self, hub, gps, index, plan, launcher=subprocess.Popen, which=shutil.which, ppm=0, bias=False):
        self.hub, self.gps, self.index, self.plan = hub, gps, index, plan
        self.ppm, self.bias = ppm, bias
        self.launcher, self.which = launcher, which
        self.state = "idle"
        self.error = ""
        self.process = None
        self.started = None
        self._tail = deque(maxlen=12)
        self._threads = []
        self._stop = threading.Event()

    def start(self):
        binary = self.which(BINARY)
        if not binary:
            self.state, self.error = "missing", INSTALL_HINT
            return False
        args = command(self.index, self.plan, binary, self.ppm, self.bias)
        stdbuf = None if os.name == "nt" and str(binary).lower().endswith(".exe") else self.which("stdbuf")
        if stdbuf:
            args = [stdbuf, "-oL"] + args      # a line at a time, so each sensor shows as it is heard
        try:
            self.process = self.launcher(args, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError as exc:
            self.state, self.error = "failed", "rtl_433 did not start: %s" % exc
            return False
        self.state, self.error, self.started = "running", "", time.monotonic()
        self._stop.clear()
        for target, name in ((self._read, "sensors"), (self._errors, "sensors-err")):
            thread = threading.Thread(target=target, args=(self.process,), daemon=True, name=name)
            thread.start()
            self._threads.append(thread)
        return True

    def _fix(self):
        try:
            return self.gps.snapshot() if self.gps is not None else None
        except Exception:
            return None

    def _read(self, process):
        stream = process.stdout
        try:
            for line in stream:
                if self._stop.is_set():
                    break
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                self.hub.feed(message, self._fix())
        except (OSError, ValueError):
            pass
        if not self._stop.is_set():
            code = process.poll()
            if code is None:
                try:
                    code = process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    code = None
            self.state = "stopped"
            self.error = self._why(code)

    def _errors(self, process):
        try:
            for line in process.stderr:
                line = line.strip()
                if line:
                    self._tail.append(line)
        except (OSError, ValueError):
            pass

    def _why(self, code):
        text = " ".join(self._tail).lower()
        if "usb_claim_interface" in text or "busy" in text:
            return "The RTL-SDR stick is busy: another program is using it."
        if "no supported devices" in text or "no matching devices" in text or "device #" in text and \
                "not found" in text:
            return "No RTL-SDR stick found at number %d." % self.index
        if "permission" in text or "access" in text:
            return "No permission to open the RTL-SDR stick. Run ./install.sh again, then replug it."
        return "rtl_433 stopped%s." % ("" if code is None else " (exit %s)" % code)

    def stop(self):
        self._stop.set()
        process, self.process = self.process, None
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads = []
        if self.state == "running":
            self.state = "idle"
        self.hub.close()

    def status(self):
        return {"state": self.state, "error": self.error, "messages": self.hub.messages,
                "sensors": len(self.hub.sensors), "plan": self.plan, "index": self.index}


# Demo mode: what rtl_433 would print on a drive, with no radio.

class _DemoOutput:
    def __init__(self, process):
        self.process = process

    def __iter__(self):
        return self

    def __next__(self):
        p = self.process
        while not p.stopped.wait(p.gap):
            line = p.next_line()
            if line:
                return line
        raise StopIteration


class DemoProcess:
    """Stands in for rtl_433: your own car's four tyres, a car that keeps behind you, cars going by, a weather
    station, a meter and a doorbell, a line every second or so."""

    MINE = ("Toyota", "0f1a2b3c", "0f1a2b4d", "0f1a2b5e", "0f1a2b6f")
    BEHIND = ("Schrader", "a17c40e2")

    def __init__(self, args, seed=7, gap=0.8, **_):
        import random
        self.args = args
        self.rand = random.Random(seed)
        self.gap = gap
        self.stopped = threading.Event()
        self.stdout = _DemoOutput(self)
        self.stderr = iter(())
        self.returncode = None
        self.n = 0

    def next_line(self):
        r, self.n = self.rand, self.n + 1
        now = time.time()
        pick = self.n % 9
        if pick in (0, 3, 6):
            model, ident = self.MINE[0], self.MINE[1 + self.n % 4]
            msg = {"model": model, "type": "TPMS", "id": ident, "pressure_kPa": 232 + r.randint(-3, 3),
                   "temperature_C": 24 + r.randint(0, 3), "rssi": -2.0 - r.random(), "snr": 30.0, "freq": 315.0}
        elif pick in (1, 5):
            msg = {"model": self.BEHIND[0], "type": "TPMS", "id": self.BEHIND[1], "pressure_PSI": 33.5,
                   "temperature_F": 77.0, "flags": 1, "rssi": -9.5 - 3 * r.random(), "snr": 18.0, "freq": 315.0}
        elif pick == 2:
            msg = {"model": r.choice(("Ford", "Hyundai-VDO", "Renault", "Citroen")), "type": "TPMS",
                   "id": "%08x" % r.randrange(1 << 32), "pressure_kPa": 220 + r.randint(0, 30),
                   "rssi": -14.0 - 6 * r.random(), "snr": 8.0, "freq": 315.0}
        elif pick == 4:
            msg = {"model": "Acurite-Tower", "id": 2741, "channel": "A", "battery_ok": 1, "temperature_C": 18.4,
                   "humidity": 61, "rssi": -12.1, "snr": 10.5, "freq": 433.92}
        elif pick == 7:
            msg = {"model": "ERT-SCM", "id": 48151623, "physical_tamper": 0, "ert_type": 7,
                   "consumption_data": 918273, "rssi": -16.0, "snr": 6.0, "freq": 915.0}
        else:
            msg = {"model": "Honeywell-ActivLink", "id": 77012, "subtype": 2, "event": "ring", "rssi": -18.0,
                   "snr": 5.0, "freq": 315.0}
        msg = dict({"time": "%.0f" % now}, **msg)
        return json.dumps(msg) + "\n"

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.stopped.wait(timeout)
        if not self.stopped.is_set():
            raise subprocess.TimeoutExpired("rtl_433", timeout)
        self.returncode = 0
        return 0

    def terminate(self):
        self.stopped.set()
        self.returncode = 0

    kill = terminate


def demo_launcher(gps=None, gap=0.8):
    return lambda args, **kwargs: DemoProcess(args, gap=gap)
