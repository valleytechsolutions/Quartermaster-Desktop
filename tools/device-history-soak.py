"""Bounded synthetic archive benchmark and offscreen history lifecycle checks.

No radio, network, account, or user log is used. Timings and memory observations
are measurements, not portable performance limits.
"""
import argparse
import csv
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QMDESK_OFFLINE"] = "1"
COLUMNS = ("MAC", "SSID", "AuthMode", "FirstSeen", "Channel", "Frequency", "RSSI",
           "CurrentLatitude", "CurrentLongitude", "Type")


def rss():
    if os.name != "nt":
        try:
            for line in Path("/proc/self/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
        except OSError:
            return None
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                    ("working", ctypes.c_size_t), ("other", ctypes.c_size_t * 6)]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    read = kernel.K32GetProcessMemoryInfo
    read.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), wintypes.DWORD]
    if not read(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return counters.working


def mac(number):
    value = "02%010x" % number
    return ":".join(value[i:i + 2] for i in range(0, 12, 2)).upper()


def archive(root, devices, logs):
    """Repeated identifiers, protocol overlap, changing names and a copied gzip."""
    folder = root / "logs"
    folder.mkdir(parents=True)
    paths = []
    for run in range(logs):
        stamp = datetime(2026, 1, run + 1, 12, tzinfo=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        path = folder / ("quartermaster_202601%02d-120000.wigle.csv" % (run + 1))
        with path.open("w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(COLUMNS)
            for number in range(devices):
                kind = "WIFI" if number % 2 else "BLE"
                writer.writerow((mac(number), "Synthetic %d revision %d" % (number, run % 2),
                                 "[WPA2-PSK-CCMP]" if kind == "WIFI" else "", stamp,
                                 6 if kind == "WIFI" else "", 2437 if kind == "WIFI" else "",
                                 -40 - number % 50, 35.0 + run * .01 + number % 50 * .00001,
                                 -100.0 + number % 50 * .00001, kind))
            writer.writerow((mac(0), "Separate Wi-Fi identity", "", stamp, 1, 2412, -55, 35, -100, "WIFI"))
            writer.writerow((mac(devices + 1), "Timestamp unavailable", "", "", "", "", -70, "", "", "BLE"))
        paths.append(path)
    copied = folder / "imported" / "identical-copy.wigle.csv.gz"
    copied.parent.mkdir()
    with paths[0].open("rb") as source, gzip.open(copied, "wb") as out:
        while block := source.read(256 * 1024):
            out.write(block)
    return paths, copied


def measure(action):
    start = time.perf_counter()
    value = action()
    return value, time.perf_counter() - start


def backend_checks(root, args):
    from qmdesk.devicehistory import DeviceHistory

    paths, copied = archive(root, args.devices, args.logs)
    store = DeviceHistory(root)
    report = {"generated_records": args.logs * (args.devices + 2), "rss_before_index": rss()}
    result, report["index_seconds"] = measure(store.sync)
    assert result["status"] == "complete" and not result["errors"], result
    assert result["devices"] == args.devices + 2, result
    assert result["observations"] == report["generated_records"], result
    report["indexed"] = result
    report["rss_after_index"] = rss()
    cached, report["unchanged_refresh_seconds"] = measure(lambda: store.sync(verify=False))
    assert cached["indexed"] == 0 and cached["unchanged"] == args.logs + 1, cached
    timings = []
    for cycle in range(args.cycles):
        filters = ({"kind": "WIFI"}, {"source": str(paths[cycle % len(paths)])},
                   {"center": (35, -100, 1000)}, {"text": "revision 1"})[cycle % 4]
        page, elapsed = measure(lambda: store.devices(filters, limit=200, offset=(cycle % 2) * 200))
        assert len(page["rows"]) <= 200 and page["total"] >= len(page["rows"])
        history, history_seconds = measure(lambda: store.history("BLE", mac(0), limit=200))
        assert history["total"] == args.logs and history["visits_total"] == args.logs, history
        assert len(history["points"]) <= 1000 and len(history["visits"]) <= 500
        assert all(row["kind"] == "BLE" for row in history["rows"])
        timings.append({"devices": elapsed, "history": history_seconds})
    separate = store.history("WIFI", mac(0))
    assert separate["total"] == args.logs and separate["device"]["name"] == "Separate Wi-Fi identity"
    unknown = store.history("BLE", mac(args.devices + 1))
    assert unknown["unknown_time"] == args.logs and unknown["visits_total"] == 0
    assert unknown["points_total"] == 0
    first = store.history("BLE", mac(0), {"source": str(paths[0])})
    assert first["total"] == 1 and first["rows"][0]["source_count"] == 2
    report["query_seconds"] = timings
    report["rss_after_queries"] = rss()
    # Reimporting a copied archive is cancellable while the previous index stays usable.
    extra = root / "logs" / "cancel-copy.wigle.csv"
    with paths[-1].open("rb") as source, extra.open("wb") as out:
        while block := source.read(256 * 1024):
            out.write(block)
    cancel = threading.Event()

    def progress(update):
        if update["phase"] in ("indexing", "summarizing"):
            cancel.set()

    before = store.status()
    interrupted, report["cancel_seconds"] = measure(lambda: store.sync(cancel=cancel, progress=progress))
    assert interrupted["status"] == "canceled", interrupted
    assert store.status()["sources"] == before["sources"]
    assert store.history("BLE", mac(0))["total"] == args.logs
    resumed, report["resume_seconds"] = measure(store.sync)
    assert resumed["status"] == "complete" and not resumed["errors"]
    assert resumed["observations"] == report["generated_records"]
    report["resumed_sources"] = store.status()["sources"]
    report["index_bytes"] = store.path.stat().st_size
    report["copy_source"] = copied.name
    return store, paths, report


def ui_checks(root, store, paths, args):
    """Exercise actual SQLite reads with Qt workers, teardown and bounded models."""
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer, qVersion
    from PySide6.QtWidgets import QApplication
    import shiboken6
    from qmdesk import qtgc
    from qmdesk.devicehistorypage import DeviceHistoryPage

    # A single identifier exceeds every table, map and timeline display budget.
    dense = root / "logs" / "dense-revisits.wigle.csv"
    identity = mac(args.devices + 2)
    first = datetime(2026, 3, 1, tzinfo=timezone.utc).timestamp()
    with dense.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        for index in range(2400):
            writer.writerow((identity, "Dense synthetic revisits", "", first + index * 660, "", "", -60,
                             35 + index * .00002, -100 + index * .00002, "BLE"))
    result = store.sync()
    assert result["status"] == "complete" and not result["errors"], result
    dense_result, dense_seconds = measure(lambda: store.history("BLE", identity))
    assert dense_result["total"] == 2400 and len(dense_result["rows"]) == 200
    assert dense_result["points_total"] == 2400 and len(dense_result["points"]) == 1000
    assert dense_result["visits_total"] == 2400 and len(dense_result["visits"]) == 500

    class TrackingStore:
        def __init__(self):
            self.active = 0
            self.lock = threading.Lock()
            self.hold = False
            self.entered, self.release = threading.Event(), threading.Event()

        def arm(self):
            self.entered.clear()
            self.release.clear()
            self.hold = True

        def call(self, method, *a, **kw):
            with self.lock:
                self.active += 1
            try:
                return getattr(store, method)(*a, **kw)
            finally:
                with self.lock:
                    self.active -= 1

        def sync(self, **kw):
            progress = kw.pop("progress", None)

            def update(value):
                if progress:
                    progress(value)
                if self.hold:
                    self.hold = False
                    self.entered.set()
                    if not self.release.wait(15):
                        raise RuntimeError("The lifecycle test did not release its indexing gate")

            return self.call("sync", progress=update, **kw)

        def devices(self, *a, **kw):
            return self.call("devices", *a, **kw)

        def history(self, *a, **kw):
            return self.call("history", *a, **kw)

        def sources(self, *a, **kw):
            return self.call("sources", *a, **kw)

        def record(self, *a, **kw):
            return self.call("record", *a, **kw)

        def trail(self, *a, **kw):
            return self.call("trail", *a, **kw)

        def near_event(self, *a, **kw):
            return self.call("near_event", *a, **kw)

        def verify_source(self, *a, **kw):
            return self.call("verify_source", *a, **kw)

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    collector = qtgc.install(app)
    tracked = TrackingStore()
    errors, beats, cycles = [], [], []
    original_hook = sys.excepthook

    def callback_error(kind, value, trace):
        errors.append("".join(traceback.format_exception(kind, value, trace)))
        traceback.print_exception(kind, value, trace, file=sys.stderr)

    sys.excepthook = callback_error
    heartbeat = QTimer()
    heartbeat.setInterval(20)
    heartbeat.timeout.connect(lambda: beats.append(time.perf_counter()))
    heartbeat.start()

    def pump(condition, seconds=15, *, check_errors=True):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if check_errors:
                assert not errors, errors
            if condition():
                return
            time.sleep(.002)
        raise AssertionError("Timed out waiting for an offscreen history operation")

    def settled(page):
        return not page._syncing and not any(page._busy.values()) and not any(page._pending.values()) \
            and not page._search_timer.isActive()

    def dispose(page):
        page.hide()
        page.shutdown()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
        assert not shiboken6.isValid(page)

    before = rss()
    page = None
    try:
        for cycle in range(args.cycles):
            started = time.perf_counter()
            page = DeviceHistoryPage(SimpleNamespace(root=root), store=tracked)
            page.resize(1280 if cycle % 2 else 800, 800)
            page.show()
            page.shown()
            pump(lambda: settled(page))
            assert 0 < page.device_model.rowCount() <= 200

            # Replace queued queries before their predecessors have returned.
            for text in ("not-a-synthetic-identifier", "Dense", "Synthetic", "Dense"):
                page.search.setText(text)
                page._query_devices()
            page.protocol.setCurrentIndex(page.protocol.findData("BLE"))
            page.source.setCurrentIndex(page.source.findData(str(dense).lower() if os.name == "nt" else str(dense)))
            pump(lambda: settled(page))
            assert page.device_model.rowCount() == 1
            assert page.device_model.rows[0]["address"] == identity
            page.select_device("BLE", identity)
            pump(lambda: settled(page))
            assert page._record_total == 2400 and page.record_model.rowCount() == 200
            assert len(page.map.records) == 1000 and len(page.timeline.visits) == 500
            latest = page.record_model.rows[0]["epoch"]
            page._page_records(1)
            pump(lambda: settled(page))
            assert page._record_offset == 200 and page.record_model.rows[0]["epoch"] < latest
            chosen = page.map.records[750]
            page._map_record(chosen)
            pump(lambda: settled(page))
            assert page._record_offset == 600 and page._record["id"] == chosen["id"]
            assert page.b_source.isEnabled()
            page._visit_picked(page.timeline.visits[350])
            pump(lambda: settled(page))
            assert page._record_offset == 200 and page.b_source.isEnabled()

            # A source-scoped selection still finds this identifier in every log.
            page.open_context([paths[cycle % len(paths)]], "BLE", mac(0))
            pump(lambda: settled(page))
            assert page._selected == ("BLE", mac(0)) and page._record_total == args.logs

            tracked.arm()
            page.update_index()
            pump(tracked.entered.is_set)
            page.select_device("BLE", identity)
            page._query_devices()
            pump(lambda: not any(page._busy.values()) and not any(page._pending.values()))
            assert page._record_total == 2400
            if cycle % 3 == 0:
                # Worker finishes after its QObject and widget tree have gone.
                dispose(page)
                page = None
                tracked.release.set()
                pump(lambda: tracked.active == 0)
            else:
                page.hide()
                page._release_hidden()
                assert not page.device_model.rows and not page.record_model.rows and not page.map.records
                tracked.release.set()
                pump(lambda: settled(page))
                assert not page.device_model.rows and not page.record_model.rows and not page.map.records
                page.show()
                page.shown()
                pump(lambda: settled(page))
                assert page._record_total == 2400 and page.record_model.rowCount() == 200
                dispose(page)
                page = None
                pump(lambda: tracked.active == 0)
            collector.collect(full=True)
            cycles.append({"seconds": time.perf_counter() - started, "rss": rss()})
        pump(lambda: tracked.active == 0)
        assert not errors, errors
        intervals = [b - a for a, b in zip(beats, beats[1:])]
        return {"qt": qVersion(), "rss_before": before, "rss_after": rss(), "cycles": cycles,
                "dense_history_seconds": dense_seconds, "dense_observations": 2400,
                "dense_map_points": len(dense_result["points"]), "dense_timeline_visits": len(dense_result["visits"]),
                "heartbeat_count": len(beats), "heartbeat_max_seconds": max(intervals, default=0),
                "heartbeat_p95_seconds": sorted(intervals)[int((len(intervals) - 1) * .95)] if intervals else 0,
                "callback_errors": errors}
    finally:
        unwinding = sys.exc_info()[0] is not None
        tracked.release.set()
        try:
            if page is not None:
                dispose(page)
            # Cleanup must finish even after the normal pumps have failed their
            # callback assertions. Never leave a swallowing hook installed if a
            # teardown check raises while propagating the original failure.
            pump(lambda: tracked.active == 0, check_errors=False)
        finally:
            heartbeat.stop()
            sys.excepthook = original_hook
        if not unwinding:
            assert not errors, errors  # Include callbacks delivered during teardown.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices", type=int, default=10000)
    parser.add_argument("--logs", type=int, default=6)
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--backend-only", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not 10 <= args.devices <= 200000 or not 2 <= args.logs <= 20 or args.devices * args.logs > 2000000:
        parser.error("Use 10–200000 devices, 2–20 logs, and at most 2000000 generated rows")
    if not 1 <= args.cycles <= 100:
        parser.error("cycles must be 1–100")
    with tempfile.TemporaryDirectory(prefix="qmdesk-history-soak-") as folder:
        root = Path(folder)
        for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
            os.environ[name] = str(root / "settings")
        os.environ["QUARTERMASTER_CONFIG"] = str(root / "settings" / "config.json")
        report = {"devices_requested": args.devices, "logs": args.logs, "cycles": args.cycles,
                  "python": sys.version, "status": "running"}
        try:
            store, paths, backend_report = backend_checks(root, args)
            report.update(backend_report)
            if not args.backend_only:
                report["ui"] = ui_checks(root, store, paths, args)
            report["status"] = "passed"
        except BaseException as exc:
            report.update(status="failed", error="%s: %s" % (type(exc).__name__, exc),
                          traceback=traceback.format_exc())
            raise
        finally:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("PASS: Device History synthetic archive checks", flush=True)


if __name__ == "__main__":
    main()
