"""ADSBee decoded USB reception, adapted from Quartermaster 1.5.16 (GPL-3.0).

The drive keeps the existing aircraft store, journal and export. Its viewer
shares snapshots with the drive and never fabricates raw Mode S frames.
"""

from functools import partial
import threading

from quartermaster import adsb, adsbee, faults, skyview, wigle


def serial(settings):
    chosen = settings.get("adsb_adsbee_serial", "")
    try:
        return adsbee.serial_number(chosen) if chosen != "" else ""
    except ValueError:
        # Corrupt preferences must neither crash startup nor select a different receiver.
        return "Invalid saved USB serial"


def present(found, chosen=""):
    try:
        adsbee.select_device(found, chosen)
        return True
    except (adsbee.Unavailable, ValueError):
        return False


def drive_options(settings):
    chosen = serial(settings)
    return {"receiver": partial(Receiver, adsbee_serial=chosen),
            "sdr": lambda: present(adsbee.devices(), chosen)}


class Native:
    source = "adsbee"

    def _native_init(self, chosen, devices, factory):
        self.adsbee_serial = chosen
        self.adsbees, self.adsbee_factory = devices or adsbee.devices, factory or adsbee.Receiver
        self._adsbee = None
        self._adsbee_serial, self._source_detail = "", ""
        self._ending, self._unplugged = False, False
        self._native_guard = threading.RLock()

    def _watch(self):
        if self._ending:
            self._end()
            self._failed_at = self.mono()
        receiver = self._adsbee
        if receiver is not None and not self._ending and receiver.poll() is not None:
            detail = receiver.error or "ADSBee reception stopped. Trying again soon"
            self._end()
            self.state, self._source_detail = adsb.FAILED, detail
            self._failed_at = self.mono()

    def _connect(self):
        self._watch()
        if self._adsbee is not None or self._stop.is_set():
            return
        try:
            device = adsbee.select_device(self.adsbees(), self._adsbee_serial or self.adsbee_serial)
        except (adsbee.Unavailable, OSError, ValueError) as exc:
            self.state = adsb.BUSY if isinstance(exc, adsbee.Busy) else adsb.NO_DONGLE
            self._source_detail = str(exc) if isinstance(exc, adsbee.Unavailable) else "ADSBee is not available"
            self._unplugged = True
            return
        if self._failed_at is not None and not self._unplugged and self.mono() - self._failed_at < adsb.RETRY_SECONDS:
            return
        self._unplugged = False
        with self._native_guard:
            if self._stop.is_set() or self._adsbee is not None:
                return
            try:
                receiver = self.adsbee_factory(device, clock=self.mono)
                self._adsbee, self._adsbee_serial = receiver, device["serial"]
                receiver.start()
                if self._stop.is_set():
                    self._end()
                    return
            except (adsbee.Unavailable, OSError, RuntimeError) as exc:
                self._end()
                self.state = adsb.BUSY if isinstance(exc, adsbee.Busy) else adsb.DENIED if isinstance(exc, PermissionError) else adsb.FAILED
                self._source_detail = ("No permission to open the ADSBee USB port" if isinstance(exc, PermissionError)
                                       else str(exc) if isinstance(exc, adsbee.Unavailable)
                                       else "Could not start ADSBee reception")
                self._failed_at = self.mono()
                return
            self.state, self._source_detail = adsb.RUNNING, "Listening with ADSBee (USB)"

    def _end(self):
        with self._native_guard:
            self._ending = True
            receiver = self._adsbee
            if receiver is not None:
                for final in (False, True):
                    try:
                        self._final_data()
                    except Exception:
                        faults.note("Finishing the ADSBee receiver")
                    if not final and not receiver.close():
                        self.state, self._source_detail = adsb.FAILED, "The ADSBee receiver is still stopping"
                        return
                if receiver.error:
                    self._source_detail = receiver.error
                self._adsbee = None
            self._ending = False

    def status(self):
        result = super().status()
        result.update(source=self.source, detail=self._source_detail or result.get("detail", ""))
        return result


class Receiver(Native, adsb.Receiver):
    def __init__(self, *args, adsbee_serial="", adsbees=None, adsbee_factory=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_init(adsbee_serial, adsbees, adsbee_factory)
        self._adsbee_gate_closed, self._adsbee_gate_at = False, None
        self._adsbee_positions = {}

    def decoded_feed(self):
        receiver = self._adsbee
        return receiver.snapshot(self.mono()) if receiver is not None else None

    def _read(self):
        data = self.decoded_feed()
        if data is None:
            return
        now = self.mono()
        if not self.gate():
            self._adsbee_gate_closed = True
            return
        if self._adsbee_gate_closed:
            self._adsbee_gate_at, self._adsbee_gate_closed = now, False
        fix = self.gps.snapshot()
        epoch = self._time(fix)
        if epoch < wigle.MIN_EPOCH:
            return
        with self._lock:
            reports, present = [], set()
            for report in data.get("aircraft", ()):
                code = report["hex"]
                present.add(code)
                heard = data["now"] - max(0.0, adsb._number(report.get("seen")) or 0.0)
                placed = data["now"] - max(0.0, adsb._number(report.get("seen_pos")) or 0.0)
                if self._adsbee_gate_at is not None and heard < self._adsbee_gate_at:
                    continue
                previous = self._adsbee_positions.get(code)
                if (self._adsbee_gate_at is not None and placed < self._adsbee_gate_at) or \
                        previous is not None and placed <= previous + 1e-6:
                    report = {key: value for key, value in report.items() if key not in ("lat", "lon", "seen_pos")}
                elif "lat" in report and "lon" in report:
                    self._adsbee_positions[code] = placed
                reports.append(report)
            self._adsbee_positions = {code: when for code, when in self._adsbee_positions.items() if code in present}
            self.sky.update({"aircraft": reports}, epoch - max(0.0, now - data["now"]), self._here(fix, epoch))

    def _final_data(self):
        self._read()


class Viewer(Native, skyview.Viewer):
    def __init__(self, *args, adsbee_serial="", adsbees=None, adsbee_factory=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_init(adsbee_serial, adsbees, adsbee_factory)
        self._shared_decoded = None

    def _connect(self):
        drive = self.drive()
        if drive is not None:
            if self._adsbee is not None:
                self._end()
                if self._adsbee is not None:
                    return
            receiver = getattr(drive, "aircraft", None)
            self.shared, self.feed = True, None
            self._shared_decoded = getattr(receiver, "decoded_feed", None)
            self.state = receiver.state if receiver is not None else (
                skyview.STARTING if getattr(drive, "_sky_waiting", False) else skyview.NO_DRIVE)
            self._source_detail = receiver.status().get("detail", "") if receiver is not None else ""
            return
        self.shared, self._shared_decoded = False, None
        super()._connect()

    def _read_feed(self, force=False):
        now = self.mono()
        if not force and now - self._feed_at < skyview.FEED_SECONDS:
            return
        self._feed_at = now
        data = self._shared_decoded() if self._shared_decoded is not None else (
            self._adsbee.snapshot(now) if self._adsbee is not None else None)
        if data is None or data["now"] == self._feed_now or not isinstance(data.get("aircraft"), list):
            return
        self._feed_now = data["now"]
        self._consume_feed(data, now - max(0.0, now - data["now"]))

    def _drain(self):
        with self._lock:
            self._offset(self.gps.snapshot())
            try:
                self._read_feed()
                if self.capture is not None:
                    self.capture.sync()
            except OSError:
                self._broken(skyview.BROKEN)

    def _final_data(self):
        with self._lock:
            self._read_feed(force=True)

    def stop(self):
        try:
            self._final_data()
        except Exception:
            faults.note("Finishing the ADSBee viewer")
        return super().stop()

    def status(self):
        result = super().status()
        result["raw"] = False
        return result
