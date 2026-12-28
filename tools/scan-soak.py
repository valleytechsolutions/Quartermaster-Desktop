"""Sustained scheduler and worker-lifecycle checks with simulated radios only."""
import argparse
from collections import deque
import gc
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from quartermaster.radio.wifi import WifiFleet  # noqa: E402
from tests.scan.test_shared_scan import FREQUENCIES, INTERNAL, Harness, Proxy, assert_partition, radio  # noqa: E402


def rss():
    if os.name == "nt":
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
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


class Reader:
    def __init__(self, adapter):
        self.adapter, self.interface = adapter, adapter["interface"]
        self.halt = threading.Event()

    def scan(self):
        self.halt.wait(.002)
        return [self.adapter["ifindex"]]


def lifecycle():
    delivered = threading.Event()
    fleet = WifiFleet([radio(i) for i in range(1, 9)], lambda *_: delivered.set(), scanner=Reader)
    try:
        fleet.start()
        assert delivered.wait(2), "No simulated scan completed"
        fleet.refresh([dict(radio(i), ifindex=i + 100) for i in range(1, 9)])
    finally:
        fleet.stop()
    assert not fleet._workers, "Wi-Fi workers survived stop"


def recording():
    adapters = [INTERNAL, radio(1, FREQUENCIES[:3]), radio(2, FREQUENCIES[3:9])]
    adapters += [radio(i) for i in range(3, 9)]
    test = Harness(adapters, cfg={"wifi_channel_priority": "auto"})
    # The test recorder itself must not retain an unbounded history of calls.
    test.requests, test.executed = deque(maxlen=64), deque(maxlen=64)
    try:
        test.settle()
        assert_partition(test.subject, FREQUENCIES)
        for turn in range(12):
            test.now += 1
            if turn % 2:
                test.adapters.append(dict(radio(8), ifindex=100 + turn))
            else:
                test.adapters = [a for a in test.adapters if a.get("interface") != "wlan8"]
            test.settle()
            assert_partition(test.subject, FREQUENCIES)
            assert test.subject.status["internal_scan_independent_count"] == 1
        source = next(s for s in test.sources() if s.get("external") and s.get("scan_plan"))
        request = source["scan_plan"].prepare(source, test.halt)
        source["scan_observer"](request, "error", .1)
        test.settle()
        assert_partition(test.subject, FREQUENCIES)
    finally:
        test.finish()
        Proxy.instances.clear()
    lifecycle()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 0 < args.minutes <= 720:
        parser.error("minutes must be between 0 and 720")
    began, cpu = time.monotonic(), time.process_time()
    started = datetime.now(timezone.utc).isoformat()
    baseline_threads, baseline_rss = threading.active_count(), None
    cycles, samples, outcome, failure = 0, [], "running", None
    next_sample = began
    last_wall = time.time()

    def report():
        data = {"result": outcome, "simulation": True, "platform": sys.platform,
            "started_utc": started, "target_minutes": args.minutes, "pid": os.getpid(),
            "tested_commit": os.environ.get("QMDESK_TEST_REVISION", ""),
            "seconds": time.monotonic() - began, "cpu_seconds": time.process_time() - cpu,
            "recordings": cycles, "topology_changes": cycles * 12, "samples": samples,
            "baseline_rss_bytes": baseline_rss, "baseline_threads": baseline_threads,
            "python": sys.version, "physical_radios_tested": False, "failure": failure}
        args.report.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.report.with_suffix(args.report.suffix + ".tmp")
        temporary.write_text(json.dumps(data, indent=2) + "\n")
        temporary.replace(args.report)

    report()
    try:
        while time.monotonic() - began < args.minutes * 60:
            recording()
            wall = time.time()
            assert wall - last_wall < 120, "Execution paused or stalled; continuous coverage was interrupted"
            last_wall = wall
            cycles += 1
            if cycles % 10 == 0:
                gc.collect()
                if cycles == 10:
                    baseline_rss = rss()
            now = time.monotonic()
            if now >= next_sample:
                sample = {"seconds": round(now - began, 2), "recordings": cycles,
                          "rss_bytes": rss(), "threads": threading.active_count(),
                          "cpu_seconds": round(time.process_time() - cpu, 3)}
                samples.append(sample)
                print(json.dumps(sample), flush=True)
                assert sample["rss_bytes"] is not None, "Cannot measure process resident memory"
                assert sample["threads"] <= baseline_threads + 2, "Worker thread growth"
                if baseline_rss is not None and sample["rss_bytes"] is not None:
                    assert sample["rss_bytes"] <= baseline_rss + 64 * 1024 * 1024, "Resident memory growth"
                report()
                next_sample = now + 60
            time.sleep(.05)
        assert time.time() - last_wall < 120, "Execution paused or stalled; continuous coverage was interrupted"
        outcome = "passed"
    except BaseException as exc:
        outcome, failure = "failed", "%s: %s" % (type(exc).__name__, exc)
        raise
    finally:
        report()
    print("PASS: simulated scan and lifecycle soak", flush=True)


if __name__ == "__main__":
    os.environ.setdefault("QMDESK_OFFLINE", "1")
    main()
