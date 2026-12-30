"""Read the connected Meshtastic node's own GPS through its local USB API.

The node database carries the local position without broadcast precision reduction.
Only want_config requests are sent; no mesh packet or radio setting is written.
"""

from datetime import datetime, timezone
import time

from quartermaster import gnss, hardware

from . import lora

PREFIX = "meshtastic:"
POLL_SECONDS = 5.0
CONFIG_TIMEOUT = 30.0


def position(body, wall):
    """A fresh GPS Position and its measured age, or None. Never invent fix quality."""
    fields = lora._pb(body)
    lat, lon = lora._fixed(fields, 1, "<i"), lora._fixed(fields, 2, "<i")
    stamp = lora._fixed(fields, 7, "<I") or lora._fixed(fields, 4, "<I")
    if lat is None or lon is None or not stamp or lora._uint(fields, 5) not in (2, 3):
        return None
    age = wall - stamp
    if not (-90e7 <= lat <= 90e7 and -180e7 <= lon <= 180e7) or not -2 <= age <= gnss.STALE_SECONDS:
        return None
    report = {"class": "TPV", "mode": 2, "lat": lat / 1e7, "lon": lon / 1e7,
              "time": datetime.fromtimestamp(stamp, timezone.utc).isoformat()}
    altitude = lora._int(fields, 3)
    if altitude is not None:
        report.update(mode=3, altMSL=altitude)
    hdop, speed = lora._uint(fields, 12), lora._uint(fields, 15)
    if hdop is not None:
        report["hdop"] = hdop / 100
    if speed is not None:
        report["speed"] = speed / 3.6
    return report, max(0.0, age), stamp


class Session:
    """One serial connection; finish each configuration download before polling again."""

    def __init__(self, gps, port, mode):
        self.gps, self.port, self.mode = gps, port, mode
        self.frames = lora.Deframer(lora.MESHTASTIC)
        self.own = None
        self.nonce = 0
        self.pending = False
        self.requested = -POLL_SECONDS
        self.last_stamp = 0

    def poll(self, now):
        if self.pending:
            if now - self.requested >= CONFIG_TIMEOUT:
                raise OSError("Meshtastic configuration timed out; reconnecting")
        elif now - self.requested >= POLL_SECONDS:
            self.nonce += 1
            if self.nonce in lora.SPECIAL_NONCES:
                self.nonce = max(lora.SPECIAL_NONCES) + 1
            self.port.write(lora.want_config(self.nonce))
            self.pending, self.requested = True, now

    def feed(self, data, now, wall):
        for body in self.frames.feed(data):
            fields = lora._pb(body)
            mine = lora._pb(lora._raw(fields, 3))
            if mine:
                self.own = lora._uint(mine, 1)
            if lora._uint(fields, 7) == self.nonce:
                self.pending = False
            node = lora._pb(lora._raw(fields, 4))
            if not self.own or lora._uint(node, 1) != self.own:
                continue
            fix = position(lora._raw(node, 3), wall)
            if fix is None:
                self.gps.why[self.gps.port] = (
                    "Waiting for a fresh GPS position; enable the node GPS and use an update interval of 5 seconds")
                continue
            report, age, stamp = fix
            if stamp <= self.last_stamp or self.gps.mode != self.mode:
                continue
            self.last_stamp = stamp
            self.gps.update(report, now=now - age, selected_mode=self.mode)
            self.gps.why[self.gps.port] = "reading Meshtastic GPS"


class GPS(gnss.GPS):
    def select(self, mode):
        if self.mode != mode:
            self.mode = mode
            with self._lock:
                self._fix, self._extra, self._updated, self._told = {}, {}, 0.0, None
                self._extra_at = {}
                self._nmea_date, self._pace = None, None

    def _search(self, stopped):
        if not str(self.mode).startswith(PREFIX):
            return super()._search(stopped)
        self.unpower()
        mode = self.mode
        path = hardware.gps_device(mode)
        if path is None:
            return False
        if not hardware.hold_port(path, "gps"):
            self.why[path] = "Waiting for the %s to release this port" % hardware.port_holder(path)
            return False
        port = None
        try:
            import serial
            port = lora.open_port(path, serial.Serial)
            port.dtr = True  # native USB CDC nodes need DTR asserted to send their API stream
            self.port, self.source = path, "Meshtastic GPS (%s)" % path
            hardware.mark_port(path, "gps")
            self.why[path] = "Waiting for the connected node's GPS"
            port.write(lora.WAKE)
            session = Session(self, port, mode)
            while not stopped.is_set() and self.mode == mode:
                session.poll(time.monotonic())
                try:
                    data = port.read(4096)
                except OSError as exc:
                    # Some native USB drivers report an empty ready read while the node is idle.
                    # Keep the connection; the outstanding config deadline still bounds recovery.
                    if "device reports readiness to read but returned no data" not in str(exc):
                        raise
                    stopped.wait(0.1)
                    continue
                session.feed(data, time.monotonic(), time.time())
                if not data:
                    stopped.wait(0.02)
        except (ImportError, OSError, ValueError) as exc:
            self.why[path] = gnss.port_error(exc, path)
        finally:
            if port is not None:
                try:
                    port.close()
                except OSError:
                    pass
            self.port, self.source = None, "none"
            hardware.mark_port(path, None)
            hardware.let_go_port(path, "gps")
            self.update({"class": "TPV", "mode": 0})
        return False
