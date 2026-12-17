"""Bounded, local channel history for ordinary Wi-Fi sweeps."""

from collections import Counter
import csv
import heapq
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from .config import is_mac
from .wifi import band_of

MAX_FILES = 12
MAX_BYTES = 4 * 1024 * 1024
MAX_DEVICES = 20000
MAX_AGE = 30 * 86400
FULL_EVERY = 4
TOP_CHANNELS = 6


def history_files(folder, stopped, now):
    def entries():
        with os.scandir(folder) as files:
            for entry in files:
                if stopped.is_set():
                    return
                if not entry.name.startswith('quartermaster_') or not entry.name.endswith('.wigle.csv'):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        if now - stat.st_mtime <= MAX_AGE:
                            yield stat.st_mtime_ns, entry.name, stat.st_size
                except OSError:
                    continue
    return heapq.nlargest(MAX_FILES, entries())


def counts(path, stopped):
    """Sample at most 4 MiB and 20,000 distinct Wi-Fi devices in a completed log."""
    result, seen, columns = Counter(), set(), None
    with path.open('rb') as source:
        used = 0
        while used < MAX_BYTES and len(seen) < MAX_DEVICES and not stopped.is_set():
            raw = source.readline(min(8193, MAX_BYTES - used))
            if not raw:
                break
            used += len(raw)
            if len(raw) > 8192 or not raw.endswith(b'\n'):
                break
            try:
                row = next(csv.reader([raw.decode('utf-8-sig', errors='replace')]))
                if columns is None:
                    if 'MAC' in row and 'Frequency' in row and 'Type' in row:
                        columns = row
                    continue
                item = dict(zip(columns, row))
                mac = item.get('MAC', '').upper()
                if item.get('Type') != 'WIFI' or not is_mac(mac) or mac in seen:
                    continue
                freq = int(item.get('Frequency', ''))
                if band_of(freq) not in ('2.4', '5', '6') or not 2412 <= freq <= 7115:
                    continue
                seen.add(mac)
                result[freq] += 1
            except (ValueError, csv.Error):
                continue
    return result


class History:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.stopped = threading.Event()
        self.ranked = ()
        self.detail = 'Learning from recent drives'
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.load, daemon=True, name='adaptive-history')
        self.thread.start()

    def stop(self):
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=0.5)

    def load(self):
        try:
            now = time.time()
            files = history_files(self.folder, self.stopped, now)
            # Cache contains file signatures and channel totals, never device identities or positions.
            signature = [list(item) for item in files]
            cache = self.folder / '.adaptive-channels.json'
            saved = {}
            try:
                if cache.stat().st_size <= 65536:
                    saved = json.loads(cache.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
            if isinstance(saved, dict) and saved.get('version') == 1 and saved.get('files') == signature:
                raw = saved.get('counts')
            else:
                raw = None
            valid = (isinstance(raw, list) and len(raw) == len(files) and all(
                isinstance(r, dict) and all(str(f).isdigit() and 2412 <= int(f) <= 7115 and
                                           type(n) is int and 0 < n <= MAX_DEVICES for f, n in r.items())
                for r in raw))
            if not valid:
                raw = [dict(counts(self.folder / name, self.stopped)) for _, name, _ in files]
            scores = Counter()
            for (stamp, _, _), sample in zip(files, raw):
                weight = 1 / (1 + max(0, now - stamp / 1e9) / (7 * 86400))
                for freq, count in sample.items():
                    freq, count = int(freq), int(count)
                    if 2412 <= freq <= 7115 and 0 < count <= MAX_DEVICES:
                        scores[freq] += count * weight
            if self.stopped.is_set():
                return
            self.ranked = tuple(sorted(scores, key=lambda f: (-scores[f], f)))
            self.detail = ('Learned from %d recent drive logs' % len(files) if scores else
                           'No usable history yet; full sweeps')
            self._save(cache, dict(version=1, files=signature, counts=raw))
        except (OSError, ValueError, TypeError):
            self.detail = 'History unavailable; full sweeps'

    def _save(self, path, data):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix='.adaptive-', suffix='.tmp', delete=False) as target:
                temporary = Path(target.name)
                json.dump(data, target)
            os.replace(temporary, path)
        except OSError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def frequencies(self, sweep, allowed, bands=()):
        if sweep % FULL_EVERY == 0:
            return []
        return [f for f in self.ranked if f in allowed and (not bands or band_of(f) in bands)][:TOP_CHANNELS]
