"""Sustained scheduler and worker-lifecycle checks with simulated radios only."""
import argparse
from collections import deque
import gc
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not 0 < args.minutes <= 240:
        parser.error("minutes must be between 0 and 240")
    began, cpu = time.monotonic(), time.process_time()
    baseline_threads, baseline_rss = threading.active_count(), None
    cycles, samples, outcome = 0, [], "failed"
    next_sample = began
    try:
        while time.monotonic() - began < args.minutes * 60:
            recording()
            cycles += 1
            if cycles % 10 == 0:
                gc.collect()
                if cycles == 10:
                    baseline_rss = rss()
            now = time.monotonic()
            if now >= next_sample:
                sample = {"seconds": round(now - began, 2), "recordings": cycles,
                          "rss_bytes": rss(), "threads": threading.active_count()}
                samples.append(sample)
                print(json.dumps(sample), flush=True)
                assert sample["threads"] <= baseline_threads + 2, "Worker thread growth"
                if baseline_rss is not None and sample["rss_bytes"] is not None:
                    assert sample["rss_bytes"] <= baseline_rss + 64 * 1024 * 1024, "Resident memory growth"
                next_sample = now + 60
            time.sleep(.05)
        outcome = "passed"
    finally:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"result": outcome, "simulation": True, "platform": sys.platform,
            "seconds": time.monotonic() - began, "cpu_seconds": time.process_time() - cpu,
            "recordings": cycles, "topology_changes": cycles * 12, "samples": samples,
            "python": sys.version, "physical_radios_tested": False}, indent=2) + "\n")
    print("PASS: simulated scan and lifecycle soak", flush=True)


if __name__ == "__main__":
    os.environ.setdefault("QMDESK_OFFLINE", "1")
    main()
