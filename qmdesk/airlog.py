"""The aircraft the RTL-SDR tab hears outside a wardrive, kept for WDGWars and Wardrift.

A wardrive logs its aircraft itself (engine adsb.Receiver). Listening on the RTL-SDR tab without one used to show the
planes and keep nothing. Now every aircraft heard there goes into the same store a wardrive keeps (adsb.Sky: one
record per aircraft, with its closest and furthest position), and becomes the same dump1090 aircraft.json.gz in the
logs folder, so the uploader sends it to WDGWars and Wardrift exactly as it sends a wardrive's.

- A file is finished when listening stops, when a wardrive takes the stick over (it logs the aircraft from then on),
  and every ROLL_SECONDS while listening goes on, so a long watch is uploaded hour by hour, not only at the end.
- Until it is finished, the file is a hidden journal written every JOURNAL_SECONDS. A crash or a power cut loses
  none of it: the next wardrive or the next listen finishes it (adsb.recover).
- Times are the GPS's when it has told one (the system clock otherwise). Nothing is kept before the clock is
  believable (wigle.MIN_EPOCH), as with every other log.
- Positions are kept with their distance from you when the GPS has a fix, and without one when it has not: WDGWars
  and Wardrift take aircraft heard from anywhere.

Everything slow (the disk) happens on this module's own thread. No Qt here.
"""

from pathlib import Path
import threading
import time

from quartermaster import adsb, faults, wigle
from quartermaster.engine import gps_epoch

POLL_SECONDS = 5.0
JOURNAL_SECONDS = 30.0
ROLL_SECONDS = 3600.0
FRESH_SECONDS = 60.0         # a plane last heard longer ago than this is not taken again


def target_for(logs, epoch):
    """The aircraft file a listen begun at epoch is saved as: named like a wardrive's, never one already there."""
    logs, serial = Path(logs), 0
    while True:
        path = logs / wigle.log_filename(epoch, serial).replace(".wigle.csv", ".aircraft.json.gz")
        if not path.exists() and not adsb.journal_path(path).exists():
            return path
        serial += 1


def reports(rows, mono_now, since=None):
    """The planes of a viewer (rows of skyview.Viewer.planes) as an aircraft.json lists them, ages counted back from
    mono_now. A plane not heard since `since` (monotonic) is left out: it was taken already."""
    out = []
    for row in rows:
        seen = row[0]
        last = getattr(seen, "last", None)
        if last is None or mono_now - last > FRESH_SECONDS or (since is not None and last <= since):
            continue
        item = {"hex": seen.hex, "seen": round(max(0.0, mono_now - last), 1)}
        for key, name in (("flight", "flight"), ("squawk", "squawk"), ("category", "category")):
            value = getattr(seen, key, None)
            if isinstance(value, str) and value.strip():
                item[name] = value.strip()
        alt = getattr(seen, "alt_baro", None)
        if alt is None:
            alt = getattr(seen, "alt_geom", None)
        if alt is not None:
            item["alt_baro"] = alt
        for key in ("gs", "track", "rssi"):
            value = getattr(seen, key, None)
            if isinstance(value, (int, float)):
                item[key] = value
        heading = getattr(seen, "heading", None)
        if "track" not in item and isinstance(heading, (int, float)):
            item["track"] = heading
        lat, lon, at = getattr(seen, "lat", None), getattr(seen, "lon", None), getattr(seen, "pos_time", None)
        if lat is not None and lon is not None and at is not None and mono_now - at <= FRESH_SECONDS:
            item.update(lat=lat, lon=lon, seen_pos=round(max(0.0, mono_now - at), 1))
        out.append(item)
    return out


class AirLog:
    """Keeps what the RTL-SDR tab's own aircraft viewer hears. source() gives that viewer, or None while there is
    none or a wardrive logs the aircraft itself. gps() gives the fix."""

    def __init__(self, logs, source, gps, clock=time.time, poll=POLL_SECONDS, roll=ROLL_SECONDS,
                 journal_every=JOURNAL_SECONDS, threads=True):
        self.logs, self.source, self.gps, self.clock = Path(logs), source, gps, clock
        self.poll, self.roll, self.journal_every, self.threads = poll, roll, journal_every, threads
        self.sky = None
        self.target = self.journal = None
        self.began = self._journaled = None
        self._since = None           # the viewer's monotonic time of the last look
        self._viewer = None
        self.saved = []              # the files finished on this run of the app, newest last
        self.kept = 0                # aircraft in the file being kept now
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._recovered = False

    # Life
    def start(self):
        if self.threads and self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="aircraft-log")
            self._thread.start()

    def stop(self):
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(self.poll + 5)
        self.finish()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                faults.note("Aircraft log")
            self._stop.wait(self.poll)

    # The work
    def status(self):
        """{"logging", "aircraft", "file", "saved"}: for the line on the Aircraft tab."""
        with self._lock:
            return {"logging": self.sky is not None, "aircraft": len(self.sky) if self.sky is not None else 0,
                    "file": self.target.name if self.target is not None else "",
                    "saved": len(self.saved), "last": self.saved[-1].name if self.saved else ""}

    def step(self):
        """One look: take what the viewer heard since the last, put it on disk now and then, and finish the file
        when listening ended or a wardrive took over."""
        viewer = self.source()
        if viewer is not None:
            try:
                shared = bool(viewer.status().get("shared"))
            except Exception:
                shared = False
            if shared:
                viewer = None
        with self._lock:
            if viewer is not self._viewer:
                if self._viewer is not None:
                    self._finish()
                self._viewer, self._since = viewer, None
            if viewer is None:
                return
            if not self._recovered:
                self._recovered = True
                try:
                    adsb.recover(self.logs)     # a listen or a wardrive a crash ended: its file is finished now
                except Exception:
                    faults.note("Finishing an earlier aircraft log")
            fix = self.gps() or {}
            epoch = gps_epoch(fix, self.clock())
            if epoch < wigle.MIN_EPOCH:
                return
            clock = getattr(viewer, "mono", None)
            mono_now = clock() if callable(clock) else time.monotonic()
            here = viewer.here(fix) if hasattr(viewer, "here") else None
            try:
                rows = viewer.planes("latest")
            except Exception:
                return
            heard = reports(rows, mono_now, self._since)
            self._since = mono_now
            if heard:
                if self.sky is None:
                    self._begin(epoch)
                self.sky.update({"now": epoch, "aircraft": heard}, epoch, here)
                self.kept = len(self.sky)
            if self.sky is None:
                return
            if self.began is not None and epoch - self.began >= self.roll:
                self._finish()
                return
            if self.sky.changed and time.monotonic() - self._journaled >= self.journal_every:
                self._save_journal(epoch)

    def finish(self):
        """Finish the file now: a wardrive is about to take the stick, or the app closes."""
        with self._lock:
            self._finish()

    def _begin(self, epoch):
        self.sky = adsb.Sky()
        self.target = target_for(self.logs, epoch)
        self.journal = adsb.journal_path(self.target)
        self.began, self._journaled = epoch, time.monotonic()

    def _save_journal(self, epoch):
        self._journaled = time.monotonic()
        try:
            self.logs.mkdir(parents=True, exist_ok=True)
            adsb.save_journal(self.journal, self.sky, self.target.name, self._stamp(epoch))
        except OSError:
            faults.note("Saving the aircraft journal")

    def _stamp(self, epoch):
        return self._stamp_of(self.sky, epoch)

    def _finish(self):
        sky, target, journal = self.sky, self.target, self.journal
        self.sky = self.target = self.journal = self.began = None
        self.kept = 0
        if sky is None:
            return None
        written = False
        try:
            self.logs.mkdir(parents=True, exist_ok=True)
            fix = self.gps() or {}
            written = adsb.write(target, sky, self._stamp_of(sky, gps_epoch(fix, self.clock())))
        except OSError:
            faults.note("Saving the aircraft log")
            return None             # the journal stays: the next listen or wardrive finishes it
        if journal is not None:
            try:
                journal.unlink(missing_ok=True)
            except OSError:
                pass
        if written:
            self.saved.append(target)
            return target
        return None

    @staticmethod
    def _stamp_of(sky, epoch):
        # Never before the last aircraft heard, should the clock fall back.
        return max([epoch] + [plane.last for plane in sky.planes.values()])
