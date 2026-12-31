"""Synthetic fixtures for the official 1.5.16 alert regressions; never play audio."""
from types import SimpleNamespace
from quartermaster import drive_watch, recon
NOW = 1800000000
FIX = {"valid": True, "latitude": 35.0, "longitude": -110.0, "age_seconds": 0, "hdop": 1.0}
class Clock:
    def __init__(self): self.now = 1000.0
    def __call__(self): return self.now
    def step(self, seconds): self.now += seconds
class Sound:
    failed = False
    def __init__(self): self.calls, self.stops = [], 0
    def play(self, tone, volume="high", kind=None, **kwargs):
        self.calls.append((kind, tone, volume)); return True
    def available(self): return True
    def stop(self): self.stops += 1
def watcher(tmp_path, threads=False):
    sound, clock = Sound(), Clock()
    w = drive_watch.DriveWatch({"drive_alert_types": list(drive_watch.TYPES)},
        SimpleNamespace(snapshot=lambda: dict(FIX)), tmp_path, player=sound,
        clock=clock, monotonic=clock, threads=threads)
    # Storage admission is independent of Desktop's existing sound quiet-period policy.
    w._sound = lambda category, now: sound.play("synthetic", kind=category)
    return w, sound
def watch(tmp_path, clock=None, player=None, fresh=False, **cfg):
    clock = clock or Clock()
    w = drive_watch.DriveWatch(cfg, SimpleNamespace(snapshot=lambda: dict(FIX)), tmp_path,
        player=player or Sound(), clock=clock, monotonic=clock, threads=False)
    w.start(NOW)
    return w
def wifi(bssid, ssid="", rssi=-60, security="WPA2"):
    return {"bssid": bssid, "ssid": ssid, "rssi": rssi, "channel": 6, "frequency": 2437,
        "security": security, "band": "2.4", "capabilities": "[WPA2-PSK-CCMP][ESS]" if security != "OPEN" else "[ESS]"}
def events(watch, count=None):
    kinds = drive_watch.TYPES if count is None else ("mine",) * count
    for index, kind in enumerate(kinds):
        watch.offer_external({"category": kind, "name": "Synthetic %d %s" % (index, kind),
            "confidence": recon.STRONG, "rssi": -50})
