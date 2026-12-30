"""Receiver position from any GPS: a USB dongle, the Cap LoRa-1262, a Grove GPS unit, or gpsd.

Ports are probed automatically: a port counts as GPS once it sends a
checksum-valid NMEA sentence.
"""

from datetime import datetime, timedelta, timezone
from functools import reduce
import json
import math
from operator import xor
import re
import socket
import threading
import time

from . import faults, hardware

UART_BAUDS = (115200, 9600, 38400, 460800)
STALE_SECONDS = 10
WAKE_SECONDS = 1.5
SPLIT_SECONDS = 1.5
SETTLE_SECONDS = 0.02
LINE_MAX = 129
CHUNK_MAX = 4096
_USB_PORT = re.compile(r"tty(USB|ACM)\d+$")
_FIXES = (b"GGA", b"RMC", b"GST")
QUALITY_NAMES = {0: "No fix", 1: "Standalone GNSS", 2: "Differential GNSS", 3: "Precise GNSS",
                 4: "RTK fixed", 5: "RTK float"}
EXTRA_FIELDS = ("satellites", "hdop", "quality", "correction_age", "station_id", "altMSL", "altHAE",
                "epx", "epy", "epv", "track")


class LineReader:
    """NMEA lines from a serial port, at most LINE_MAX bytes each.

    pyserial's read_until() asks the port for one byte per system call. The receiver talks all the time, so
    this reads what is waiting in one go and splits it into lines instead. A partial line gets a short settling
    interval to avoid one read per byte. Each call has a deadline in addition to the port's own read timeout,
    so a slow stream cannot prevent the caller from checking cancellation. Interrupted sentences are discarded
    when a new sentence starts; partial sentences otherwise survive a timeout."""

    def __init__(self, port, timeout=0.5):
        self.port, self.buffer, self.timeout = port, b"", timeout

    def line(self):
        deadline, settle = time.monotonic() + self.timeout, True
        while True:
            end = self.buffer.find(b"\n", 0, LINE_MAX)
            if end >= 0:
                line, self.buffer = self.buffer[:end + 1], self.buffer[end + 1:]
                start = line.rfind(b"$")
                return line[start:] if start >= 0 else line
            if len(self.buffer) >= LINE_MAX:
                line, self.buffer = self.buffer[:LINE_MAX], self.buffer[LINE_MAX:]
                return line
            if time.monotonic() >= deadline:
                return b""
            waiting = getattr(self.port, "in_waiting", 0) or 0
            if not waiting and self.buffer and settle:
                time.sleep(min(SETTLE_SECONDS, max(0, deadline - time.monotonic())))
                if time.monotonic() >= deadline:
                    return b""
                waiting = getattr(self.port, "in_waiting", 0) or 0
                settle = waiting > 0
            chunk = self.port.read(min(max(1, waiting), CHUNK_MAX))
            if not chunk:
                return b""
            if chunk.startswith(b"$"):
                self.buffer = b""
            self.buffer += chunk


def _coordinate(value, hemisphere, degrees):
    if hemisphere not in (("N", "S") if degrees == 2 else ("E", "W")):
        raise ValueError("Invalid coordinate hemisphere")
    if not re.fullmatch(rf"[0-9]{{{degrees + 2}}}(?:\.[0-9]+)?", value):
        raise ValueError("Invalid coordinate")
    minutes = float(value[degrees:])
    coordinate = int(value[:degrees]) + minutes / 60
    if minutes >= 60 or coordinate > (90 if degrees == 2 else 180):
        raise ValueError("Coordinate outside bounds")
    return -coordinate if hemisphere in ("S", "W") else coordinate


def nmea_fix(line):
    """A checksum-valid position or GST uncertainty report, without inventing accuracy."""
    if not line or len(line) > 128 or not line.startswith(b"$") or line[3:6] not in _FIXES:
        return None
    body, sep, expected = line[1:].rstrip(b"\r\n").partition(b"*")
    if not sep or not re.fullmatch(b"[0-9a-fA-F]{2}", expected):
        return None
    if reduce(xor, body, 0) != int(expected, 16):
        return None
    try:
        fields = body.decode("ascii").split(",")
        if not re.fullmatch(r"(?:G[A-Z]|BD)(GGA|RMC|GST)", fields[0]):
            return None
        result = {"class": "TPV", "mode": 1}
        if fields[0].endswith("GST"):
            result["mode"] = 2  # metadata only: update() does not refresh the position's age
            for index, key in ((6, "epy"), (7, "epx"), (8, "epv")):
                if fields[index]:
                    value = float(fields[index])
                    if math.isfinite(value) and value >= 0:
                        result[key] = value
            return result
        if fields[0].endswith("RMC"):
            result["rmc"] = True
            if fields[2] != "A":
                return result
            lat, ns, lon, ew = fields[3:7]
            clock = fields[1]
            if re.fullmatch(r"[0-9]{6}", fields[9]) and re.fullmatch(r"[0-9]{6}(?:\.[0-9]{1,6})?", clock):
                utc = datetime.strptime(fields[9] + clock, "%d%m%y%H%M%S" + (".%f" if "." in clock else ""))
                result["time"] = utc.replace(tzinfo=timezone.utc).isoformat()
            if fields[7]:
                knots = float(fields[7])
                if math.isfinite(knots):
                    result["speed"] = knots * 0.514444
            if fields[8]:
                course = float(fields[8])
                if math.isfinite(course) and 0 <= course <= 360:
                    result["track"] = course % 360
        else:
            if _clock(fields[1]) is not None:
                result["clock"] = fields[1]
            result["quality"] = int(fields[6]) if fields[6].isdigit() else 0
            result.update(correction_age=None, station_id=None)
            if len(fields) > 13 and fields[13]:
                correction_age = float(fields[13])
                if math.isfinite(correction_age) and correction_age >= 0:
                    result["correction_age"] = correction_age
            if len(fields) > 14 and re.fullmatch(r"[0-9]{1,4}", fields[14]):
                result["station_id"] = fields[14]
            if fields[7].isdigit():
                result["satellites"] = int(fields[7])
            if fields[8]:
                hdop = float(fields[8])
                if math.isfinite(hdop):
                    result["hdop"] = hdop
            if fields[6] not in {"1", "2", "3", "4", "5"}:
                return result
            lat, ns, lon, ew = fields[2:6]
            if fields[9] and fields[10] == "M":
                altitude = float(fields[9])
                if math.isfinite(altitude):
                    result["altMSL"] = altitude
                    if len(fields) > 12 and fields[11] and fields[12] == "M":
                        separation = float(fields[11])
                        if math.isfinite(separation):
                            result["altHAE"] = altitude + separation
        result.update(mode=2, lat=_coordinate(lat, ns, 2), lon=_coordinate(lon, ew, 3))
        return result
    except (ValueError, IndexError, UnicodeError):
        return None


def _clock(value):
    """A validated NMEA time of day, preserving the receiver's fractional seconds."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{6}(?:\.[0-9]{1,6})?", value):
        return None
    try:
        return datetime.strptime(value, "%H%M%S" + (".%f" if "." in value else "")).time()
    except ValueError:
        return None


def _mark_gpsd(message):
    """The ports where gpsd found a GPS are GPS ports: nothing else may write to them.

    gpsd says DEVICE as soon as it opens a port, which its hotplug rules do for any CP210x, before it knows what is
    there. Only a port with a driver, or one that gave a fix, is a GPS, and a port known to be a node stays one."""
    devices = message.get("devices") if message.get("class") == "DEVICES" else [message]
    for device in devices if isinstance(devices, list) else ():
        if not isinstance(device, dict):
            continue
        path = device.get("path") or device.get("device")
        found = bool(device.get("driver")) and device.get("activated") != 0 or \
            message.get("class") == "TPV" and device.get("mode") in (2, 3)
        if found and isinstance(path, str) and path.startswith("/") and hardware.port_mark(path) not in ("gps",
                                                                                                         "node"):
            hardware.mark_port(path, "gps")


def port_error(exc, path=None):
    """Why a serial port could not be read, in words for the Hardware page."""
    text = str(exc)
    if isinstance(exc, PermissionError) or getattr(exc, "errno", None) == 13 or "ermission denied" in text:
        return hardware.serial_permission(path)
    if "exclusively lock" in text or getattr(exc, "errno", None) == 16 or "multiple access" in text:
        return "held by another program (gpsd, ModemManager or a serial terminal)"
    if getattr(exc, "errno", None) == 2 or "No such file" in text or "cannot find the file" in text:
        return "gone: unplugged"
    return "could not be read: %s" % (getattr(exc, "strerror", None) or text)[:120]


class GPS:
    """Thread-safe latest fix with explicit freshness."""

    def __init__(self, source="auto", candidates=None, rails=None, power=True):
        """source: "auto", "gpsd", "off" or a serial port path. candidates() lists ports to probe.

        rails switches on the cap and Grove supplies before a port that is not USB is tried."""
        self.mode = source
        self.candidates = candidates
        self.rails = rails
        self.power = power
        self.source = "none"
        self.port = None
        self._fix = {}
        self._extra = {}
        self._extra_at = {}
        self._updated = 0.0
        self._told = None
        self._nmea_date = None
        self._pace = None
        self._lock = threading.Lock()
        # Why the GPS is not reading a port, for the Hardware page: {path: words}, and what gpsd said.
        self.why = {}
        self.gpsd_state = ""

    def update(self, value, now=None, selected_mode=None):
        if value.get("class") != "TPV":
            return
        now = time.monotonic() if now is None else now
        mode = value.get("mode", 0)
        # gpsd and NMEA can split an epoch. A partial report must not erase a
        # real fix or refresh its age.
        partial = type(mode) is int and mode in (2, 3) and not {"lat", "lon"} <= value.keys()
        fix = {"mode": mode if type(mode) is int and mode in (0, 1, 2, 3) else 0, "valid": False}
        lat, lon = value.get("lat"), value.get("lon")
        if (fix["mode"] in (2, 3) and type(lat) in (float, int) and type(lon) in (float, int)
                and math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            fix.update(valid=True, latitude=lat, longitude=lon)
            for key in ("speed",):
                item = value.get(key)
                if type(item) in (int, float) and math.isfinite(item) and item >= 0:
                    fix[key] = item
            if isinstance(value.get("time"), str):
                fix["utc"] = value["time"][:64]
        with self._lock:
            if selected_mode is not None and selected_mode != self.mode:
                return
            # Metadata and position move together under the source-selection lock. A source change must not
            # leave one half of an old report in the newly selected receiver's state.
            for key in EXTRA_FIELDS:
                if key in value:
                    item = value[key]
                    if key == "station_id":
                        if item is not None and not (isinstance(item, str) and re.fullmatch(r"[0-9]{1,4}", item)):
                            continue
                    elif item is None and key == "correction_age":
                        pass
                    elif type(item) not in (int, float) or not math.isfinite(item):
                        continue
                    elif key == "quality" and (type(item) is not int or item not in QUALITY_NAMES):
                        continue
                    elif key == "satellites" and (type(item) is not int or not 0 <= item <= 999):
                        continue
                    elif key not in ("altMSL", "altHAE") and item < 0:
                        continue
                    elif key == "track" and item > 360:
                        continue
                    self._extra[key] = item
                    self._extra_at[key] = now
            if partial:
                return
            if fix["valid"]:
                self._join(fix, value, now)
            else:
                # An explicit loss of fix ends the current epoch. A later GGA must not inherit its speed,
                # date or RTK quality, although told() retains the last known clock for its existing callers.
                self._nmea_date, self._pace = None, None
                for key in EXTRA_FIELDS:
                    if key not in ("satellites", "hdop"):
                        self._extra.pop(key, None)
                        self._extra_at.pop(key, None)
            self._fix, self._updated = fix, now
            if "utc" in fix:
                self._told = (fix["utc"], now)

    def _join(self, fix, value, now):
        """Join fresh NMEA halves under the lock; gpsd and metadata-only reports are independent.

        The date may follow successive GGA epochs while the stream stays fresh, including midnight rollover.
        Speed belongs only to the exact RMC epoch and expires separately from a continuing position stream.
        Metadata retains its own timestamps in _extra_at rather than being renewed by the joined half.
        """
        if value.get("rmc") is True:
            self._nmea_date, self._pace = None, None
            try:
                at = datetime.fromisoformat(fix.get("utc", "").replace("Z", "+00:00"))
            except ValueError:
                return
            if at.tzinfo is None:
                return
            self._nmea_date = (at, now)
            self._pace = (at, fix.get("speed"), now)
            return
        clock = _clock(value.get("clock"))
        anchor = self._nmea_date
        if clock is None or anchor is None or not 0 <= now - anchor[1] <= STALE_SECONDS:
            return
        try:
            heard = anchor[0] + timedelta(seconds=now - anchor[1])
            at = datetime.combine(heard.date(), clock, tzinfo=heard.tzinfo)
            if at < heard - timedelta(hours=12):
                at += timedelta(days=1)
            elif at > heard + timedelta(hours=12):
                at -= timedelta(days=1)
        except (ValueError, OverflowError):
            return
        fix["utc"] = at.isoformat()
        self._nmea_date = (at, now)
        pace = self._pace
        if pace is not None and pace[0] == at and pace[1] is not None and 0 <= now - pace[2] <= SPLIT_SECONDS:
            fix["speed"] = pace[1]

    def told(self):
        """The UTC time of the last fix that carried one and the monotonic time it came at, or None. It stays after
        the fix is lost: the CardputerZero has no battery clock, so this is the best time it has."""
        with self._lock:
            return self._told

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            fix = dict(self._fix)
            fix.update({key: value for key, value in self._extra.items()
                        if now - self._extra_at.get(key, 0) <= STALE_SECONDS})
            age = max(0.0, now - self._updated) if self._updated else None
        fix["age_seconds"] = age
        fix["valid"] = bool(fix.get("valid") and age is not None and age <= STALE_SECONDS)
        fix["status"] = "fix" if fix["valid"] else ("stale" if age is not None and age > STALE_SECONDS else "no_fix")
        fix["source"] = self.source
        fix["fix_quality"] = QUALITY_NAMES.get(fix.get("quality"), "GNSS fix") if fix["valid"] else "No fix"
        if not fix["valid"]:
            for key in ("latitude", "longitude", "utc", "altHAE", "altMSL", "speed", "track", "quality",
                        "correction_age", "station_id", "epx", "epy", "epv"):
                fix.pop(key, None)
        return fix

    def run(self, stopped):
        try:
            while not stopped.is_set():
                try:
                    if self._search(stopped):
                        continue
                except Exception:
                    faults.note("GPS")
                stopped.wait(2)
        finally:
            self.unpower()

    def _search(self, stopped):
        """One round of looking for a receiver. True when a gpsd session just ended and is worth trying again."""
        if not self.power or self.mode in ("off", "gpsd") or _USB_PORT.search(self.mode):
            self.unpower()
        if self.mode == "off":
            return False
        if self.mode in ("auto", "gpsd") and self._gpsd(stopped):
            return True
        if self.mode != "gpsd" and not stopped.is_set():
            self._serial(stopped)
        return False

    def unpower(self):
        if self.rails is not None:
            self.rails.restore("gps")

    def _ports(self):
        if self.mode not in ("auto", "gpsd", "off"):
            return [{"path": self.mode, "label": "Custom port"}]
        if self.candidates is None:
            from .hardware import gps_candidates
            return gps_candidates()
        return self.candidates()

    def _gpsd(self, stopped):
        """Return True after a working gpsd session ends, False when unavailable."""
        try:
            sock = socket.create_connection(("127.0.0.1", 2947), 1)
        except OSError:
            self.gpsd_state = "not running"
            return False
        self.gpsd_state = "running, waiting for its report"
        try:
            with sock:
                sock.settimeout(1)
                sock.sendall(b'?WATCH={"enable":true,"json":true};\n')
                buffer, deadline, working, mode = b"", time.monotonic() + 5, False, self.mode
                while not stopped.is_set() and self.mode == mode:
                    try:
                        part = sock.recv(8192)
                    except socket.timeout:
                        if not working and time.monotonic() >= deadline:
                            self.gpsd_state = "running, but sent no position report in 5 seconds"
                            return False
                        continue
                    if not part:
                        return working
                    buffer += part
                    if len(buffer) > 65536:
                        return working
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        try:
                            message = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(message, dict):
                            continue
                        if message.get("class") == "DEVICES" and message.get("devices") == []:
                            self.gpsd_state = "running, with no receiver"
                            return False
                        if message.get("class") in ("DEVICES", "DEVICE", "TPV"):
                            _mark_gpsd(message)
                        if message.get("class") == "SKY":
                            used = [s for s in message.get("satellites", []) if isinstance(s, dict) and s.get("used")]
                            with self._lock:
                                self._extra["satellites"] = len(used)
                                self._extra_at["satellites"] = time.monotonic()
                        if message.get("class") == "TPV":
                            working = True
                            self.gpsd_state = "reading"
                            self.source = "gpsd"
                            self.update(message, selected_mode=mode)
        except OSError:
            return False
        finally:
            if self.source == "gpsd":
                self.source = "none"
        return False

    def _serial(self, stopped):
        try:
            import serial
        except ImportError:
            return
        mode = self.mode
        ports = self._ports()
        paths = {c["path"] for c in ports}
        for gone in [p for p in self.why if p not in paths]:
            self.why.pop(gone, None)
        for candidate in ports:
            path = candidate["path"]
            if hardware.port_mark(path) in ("node", "lora", "dragon"):
                self.why[path] = "a %s answered on it" % {"node": "Quartermaster node", "lora": "LoRa radio",
                                                           "dragon": "Dragon Detector"}[hardware.port_mark(path)]
                continue
            if not hardware.hold_port(path, "gps"):
                holder = hardware.port_holder(path)
                self.why[path] = "busy: the %s is using it" % {"lora": "LoRa radio search", "node": "node finder",
                                                                "flash": "firmware flasher"}.get(holder, holder)
                continue
            try:
                if self._try(serial, candidate, mode, stopped):
                    return
            finally:
                hardware.let_go_port(path, "gps")
            if stopped.is_set() or self.mode != mode:
                return

    def _try(self, serial, candidate, mode, stopped):
        """Read one port at each speed in turn. True once a receiver that answered there has gone quiet."""
        path = candidate["path"]
        usb = bool(_USB_PORT.search(path))
        if not usb and self.power and self.rails is not None and self.rails.on():
            stopped.wait(WAKE_SECONDS)
        for baud in candidate.get("bauds", UART_BAUDS):
            if stopped.is_set() or self.mode != mode:
                return False
            try:
                with serial.Serial(path, baud, timeout=0.5, exclusive=True) as port:
                    valid_until = time.monotonic() + 3
                    seen = False
                    last_report = time.monotonic()
                    lines = LineReader(port)
                    while not stopped.is_set() and self.mode == mode:
                        line = lines.line()
                        if stopped.is_set() or self.mode != mode:
                            break
                        report = nmea_fix(line)
                        self.serial_received(port, candidate, baud, line, report)
                        if report is not None:
                            last_report = time.monotonic()
                            if not seen:
                                hardware.mark_port(path, "gps")
                                if usb:
                                    self.unpower()
                            seen = True
                            self.why[path] = "reading"
                            self.source = "%s (%s)" % (candidate.get("label", "GPS"), path)
                            self.port = path
                            self.update(report, selected_mode=mode)
                        elif not seen and time.monotonic() > valid_until:
                            break  # wrong baud or not a GPS: try the next
                        elif seen and time.monotonic() - last_report > 15:
                            hardware.mark_port(path, None)
                            break  # receiver unplugged or silent: probe again
                    if seen:
                        self.port, self.source = None, "none"
                        return True
            except (OSError, ValueError) as exc:
                self.why[path] = port_error(exc, path)
                return False  # port busy or gone: next candidate
            finally:
                self.port, self.source = None, "none"
                self.serial_closed()
        if hardware.port_mark(path) is None:
            hardware.mark_port(path, "checked")
        self.why[path] = "no GPS data at %s baud" % "/".join(str(b) for b in UART_BAUDS)
        return False

    def serial_received(self, port, candidate, baud, line, report):
        """Desktop receivers may feed corrections through this same owned connection."""

    def serial_closed(self):
        """Release optional per-connection resources before another port is opened."""
