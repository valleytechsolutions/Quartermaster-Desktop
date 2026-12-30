"""LG290P rover support and optional corrections on the GPS-owned serial connection."""
from collections import deque
from functools import reduce
from operator import xor
import re
import time

from quartermaster import gnss, hardware
from . import ntrip, rtkconfig
from .meshtasticgps import GPS as MeshtasticGPS

PREFIX = "lg290p:"


def fields(line):
    if not line.startswith(b"$") or len(line) > 512:
        return None
    body, separator, checksum = line[1:].strip().partition(b"*")
    if not separator or not re.fullmatch(b"[0-9a-fA-F]{2}", checksum) or reduce(xor, body, 0) != int(checksum, 16):
        return None
    try:
        return body.decode("ascii").split(",")
    except UnicodeError:
        return None


def command(body):
    return ("$%s*%02X\r\n" % (body, reduce(xor, body.encode("ascii"), 0))).encode("ascii")


class GPS(MeshtasticGPS):
    def __init__(self, *args, corrections=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.correction_settings = rtkconfig.validated(corrections or dict(rtkconfig.DEFAULTS))
        self.revision = 0
        self.connection_revision = -1
        self.client = None
        self.retiring_client = None
        self._gga = None
        self._rate = deque(maxlen=64)
        self.receiver = {}
        self.queried = False

    def configure_rtk(self, values):
        settings = rtkconfig.validated(values)
        with self._lock:
            self.correction_settings = settings
            self.revision += 1
            client = self.client
        if client is not None:
            client.cancel()

    def select(self, mode):
        if mode != self.mode:
            with self._lock:
                self.revision += 1
                self._gga = None
                self._rate.clear()
                self.receiver = {}
                client = self.client
            if client is not None:
                client.cancel()
        super().select(mode)

    def _ports(self):
        if str(self.mode).startswith(PREFIX):
            path = hardware.gps_device(self.mode)
            return [{"path": path, "label": "Quectel LG290P", "bauds": (460800, 115200, 38400, 9600)}] if path else []
        return super()._ports()

    def current_gga(self, revision=None):
        with self._lock:
            current = self._gga if revision is None or revision == self.revision else None
        return current[1] if current and time.monotonic() - current[0] <= gnss.STALE_SECONDS else None

    def _retire_client(self):
        """Serial-thread ownership: at most one active or retiring network worker, never a blocking join."""
        if self.client is not None:
            self.client.cancel()
            self.retiring_client, self.client = self.client, None
        if self.retiring_client is not None and not self.retiring_client.is_alive():
            self.retiring_client = None

    def serial_received(self, port, candidate, baud, line, report):
        now = time.monotonic()
        if report is not None and line[3:6] == b"GGA":
            with self._lock:
                self._rate.append(now)
                self._gga = (now, line.strip() + b"\r\n") if report.get("quality") in (1, 2, 3, 4, 5) else None
        if not str(self.mode).startswith(PREFIX):
            return
        with self._lock:
            revision, settings = self.revision, self.correction_settings
        if self.connection_revision != revision:
            self._retire_client()
            self.connection_revision = revision
        if self.retiring_client is not None and not self.retiring_client.is_alive():
            self.retiring_client = None
        if report is not None and not self.queried:
            port.write_timeout = 1
            for body in ("PQTMVERNO", "PQTMCFGRCVRMODE,R", "PQTMCFGPROT,R,1,1"):
                port.write(command(body))
            self.queried = True
            with self._lock:
                self.receiver.update(baud=baud, port=candidate["path"])
        parts = fields(line) if line.startswith(b"$PQTM") else None
        if parts:
            with self._lock:
                if parts[0] == "PQTMVERNO" and len(parts) >= 2 and parts[1].startswith("LG290P"):
                    self.receiver.update(model="LG290P", firmware=parts[1][:64])
                elif parts[:2] == ["PQTMCFGRCVRMODE", "OK"] and len(parts) == 3:
                    self.receiver["rover"] = parts[2] == "1"
                elif parts[:2] == ["PQTMCFGPROT", "OK"] and len(parts) >= 5 and parts[2:4] == ["1", "1"]:
                    try:
                        self.receiver["rtcm_input"] = bool(int(parts[4], 16) & 4)
                    except ValueError:
                        pass
        with self._lock:
            receiver = dict(self.receiver)
            current = revision == self.revision
        eligible = current and settings["enabled"] and receiver.get("model") == "LG290P" \
            and receiver.get("rover") is True and receiver.get("rtcm_input") is True
        if not eligible:
            self._retire_client()
        elif self.client is None and self.retiring_client is None:
            client = ntrip.Client(settings, lambda: self.current_gga(revision))
            with self._lock:
                # A UI settings change may have occurred while this line was being handled.
                if revision == self.revision:
                    self.client = client
                    client.start()
        if self.client is not None:
            for frame in self.client.take():
                if port.write(frame) != len(frame):
                    raise OSError("GPS correction write was incomplete")

    def serial_closed(self):
        self._retire_client()
        with self._lock:
            self._gga, self.queried = None, False
            self._rate.clear()
            self.receiver = {}
            self._extra, self._extra_at = {}, {}
        self.update({"class": "TPV", "mode": 0})

    def snapshot(self, now=None):
        fix = super().snapshot(now)
        with self._lock:
            receiver = dict(self.receiver)
            rate = tuple(self._rate)
            enabled = self.correction_settings["enabled"]
        if len(rate) >= 2 and rate[-1] > rate[0] and time.monotonic() - rate[-1] < 3:
            receiver["rate_hz"] = (len(rate) - 1) / (rate[-1] - rate[0])
        fix["receiver"] = receiver
        client = self.client
        if client is not None:
            fix["corrections"] = client.snapshot()
        elif not enabled:
            fix["corrections"] = {"state": "off", "message": "RTK corrections are off"}
        elif not str(self.mode).startswith(PREFIX):
            fix["corrections"] = {"state": "waiting", "message": "Select the LG290P GPS source to use corrections"}
        elif self.retiring_client is not None:
            fix["corrections"] = {"state": "waiting", "message": "Closing previous correction connection"}
        elif receiver.get("rover") is False:
            fix["corrections"] = {"state": "waiting", "message": "Receiver is not in rover mode"}
        elif receiver.get("rtcm_input") is False:
            fix["corrections"] = {"state": "waiting", "message": "Receiver RTCM input is disabled"}
        else:
            fix["corrections"] = {"state": "waiting", "message": "Waiting for an identified LG290P rover"}
        return fix


def description(fix):
    """Hardware-page details; displayed decimal places are not an accuracy claim."""
    lines = ["No fresh GPS fix. Waiting for a receiver position."]
    if fix.get("valid"):
        lines = ["%s from %s" % (fix.get("fix_quality", "GNSS fix"), fix.get("source", "GPS")),
                 "%.8f, %.8f  ·  %s satellites  ·  HDOP %s" %
                 (fix["latitude"], fix["longitude"], fix.get("satellites", "?"), fix.get("hdop", "?"))]
    height = fix.get("altMSL")
    if isinstance(height, (int, float)):
        lines.append("Altitude %.3f m above mean sea level" % height)
    receiver = fix.get("receiver") or {}
    details = []
    if receiver.get("baud"):
        details.append("%s baud" % receiver["baud"])
    if receiver.get("rate_hz"):
        details.append("%.1f GNSS reports/s" % receiver["rate_hz"])
    if receiver.get("firmware"):
        details.append(receiver["firmware"])
    if details:
        lines.append(" · ".join(details))
    if fix.get("quality") in (4, 5) or fix.get("correction_age") is not None:
        age = fix.get("correction_age")
        lines.append("Receiver correction age: %s · Base station: %s" %
                     ("%.1f s" % age if isinstance(age, (int, float)) else "not reported", fix.get("station_id") or "not reported"))
    corrections = fix.get("corrections") or {}
    if corrections:
        lines.append(corrections.get("message", ""))
        if corrections.get("bytes"):
            lines.append("%s correction bytes received" % format(corrections["bytes"], ","))
    if fix.get("quality") == 1:
        lines.append("Standalone positioning is usable now. RTK requires a correction service or local base station.")
    return "\n".join(lines)
