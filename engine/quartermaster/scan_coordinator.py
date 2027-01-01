"""Desktop integration for the upstream managed USB channel scheduler."""

import os
import threading

from . import faults
from .wifi import WifiFleet as LegacyFleet
from .radio import selected_scan, shared_scan, wifi


class Scanner(wifi.AdapterScanner):
    def __init__(self, adapter, *, slots):
        super().__init__(adapter)
        self.slots = slots

    def scan(self):
        # Match the helper's four-scan execution budget. Waiting for capacity is
        # not a radio failure and must not quarantine an otherwise healthy share.
        if not self.adapter.get("external"):
            return super().scan()
        while not self.halt.is_set():
            if self.slots.acquire(timeout=.1):
                try:
                    if self.halt.is_set():
                        return []
                    return super().scan()
                finally:
                    self.slots.release()
        return []


class Fleet(wifi.WifiFleet):
    """Keep controller updates serialized and restore leases away from the UI."""

    def __init__(self, adapters, sink, interval, *, cfg, logs, active=None,
                 controller=shared_scan.Shared, scanner=None,
                 recovery=selected_scan.RecoveryGroup):
        self.scan_slots = threading.BoundedSemaphore(4)
        scanner = scanner or (lambda adapter: Scanner(adapter, slots=self.scan_slots))
        super().__init__(adapters, sink, interval, scanner=scanner)
        self._policy_lock = threading.Lock()
        self._cleanup = None
        self._blocked = []
        self.recovery = recovery(selected=[a["interface"] for a in adapters if a.get("external")])
        options = dict(cfg, wifi_channel_priority="popular" if cfg.get("adaptive_wardriving") else "auto")
        self.coordinator = controller(options, logs, active=active, stopping=self.stopped.is_set)

    def refresh(self, adapters):
        with self._policy_lock:
            if self.stopped.is_set():
                return
            self._blocked = [a["interface"] for a in adapters if self.recovery.blocked(a)]
            sources = self.coordinator.attach([a for a in adapters if a["interface"] not in self._blocked])
            self.coordinator.reserve(sources)
            super().refresh(sources)

    def stop(self):
        # Fence results immediately. A slow driver or NetworkManager restoration
        # must not block the GUI. The worker retains the controller until cleanup
        # completes; helper leases prevent a new recording taking an unsafe radio.
        with self.lock:
            self.stopped.set()
            for _, gone, _ in self.running.values():
                gone.set()
            self.running.clear()
            if self._cleanup is not None:
                return
            self._cleanup = threading.Thread(target=self._finish, daemon=True, name="wifi-restore")
        self.events.wake()
        self._cleanup.start()

    def _finish(self):
        try:
            super().stop()
        finally:
            try:
                with self._policy_lock:
                    self.coordinator.close()
            except Exception:
                faults.note("Restoring shared Wi-Fi scans")
            finally:
                self.recovery.close()

    def coordination_status(self):
        report = dict(self.coordinator.status, recovery_blocked=list(self._blocked))
        if self.recovery.status in ("pending", "recovery-unavailable"):
            report.update(state="restore-pending", reason="Restoring previous USB scan ownership")
        return report

    def status(self):
        report = self.coordination_status()
        assigned = {row["interface"]: row for row in report.get("assignments", ())}
        result = super().status()
        for row in result:
            share = assigned.get(row["interface"])
            if share is not None:
                row["assigned_channels"] = share["channels"]
                row["assigned_bands"] = list(share["bands"])
            row["coordination_state"] = report["state"]
        return result


def enabled(factory, cfg):
    return factory is LegacyFleet and os.name != "nt" and not any(cfg.get(k) for k in ("deep_scan", "direct_scan"))


def create(factory, adapters, sink, interval, *, cfg, logs, active=None):
    """Windows and custom radio backends keep their established scanner."""
    if enabled(factory, cfg):
        return Fleet(adapters, sink, interval, cfg=cfg, logs=logs, active=active)
    return factory(adapters, sink, interval)


def status(fleet, cfg):
    if fleet is None:
        return {"state": "off"}
    query = getattr(fleet, "coordination_status", None)
    if query is not None:
        return query()
    pool = getattr(fleet, "pool", None)
    if pool is not None:
        return dict(pool.status(), state="pooled", reason="")
    if os.name == "nt":
        count = len(getattr(fleet, "interfaces", ()))
        return {"state": "independent", "reason": "Windows picks the channels" + (
            "; %d adapters start their sweeps at different times" % count if count > 1 else "")}
    if any(cfg.get(k) for k in ("deep_scan", "direct_scan")):
        return {"state": "incompatible", "reason": "Channel sharing needs Deep scan and Direct scans off"}
    return {"state": "independent", "reason": "This scan backend manages its own channels"}
