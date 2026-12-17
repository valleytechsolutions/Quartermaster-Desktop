"""History learning stays bounded and channel selection always preserves full sweeps."""

import csv
import json
import os
import threading
import time

from quartermaster import adaptive, config, deepscan, radio_helper, wifi


def log(folder, name, rows):
    path = folder / ('quartermaster_' + name + '.wigle.csv')
    with path.open('w', newline='', encoding='utf-8') as target:
        writer = csv.writer(target)
        writer.writerow(['WigleWifi-1.6'])
        writer.writerow(['MAC', 'Frequency', 'Type'])
        writer.writerows(rows)
    return path


def test_history_counts_devices_and_recency(tmp_path):
    rows = [('02:00:00:00:00:01', 2412, 'WIFI')] * 30
    log(tmp_path, 'recent', rows + [('02:00:00:00:00:02', 5180, 'WIFI'),
                                  ('02:00:00:00:00:03', 5180, 'WIFI'),
                                  ('02:00:00:00:00:04', 2412, 'BLE')])
    old = log(tmp_path, 'old', [('02:00:00:00:00:05', 2462, 'WIFI')])
    os.utime(old, (time.time() - 31 * 86400,) * 2)
    history = adaptive.History(tmp_path)
    history.load()
    assert history.ranked == (5180, 2412)
    assert history.frequencies(0, {5180, 2412}) == []
    assert history.frequencies(1, {5180, 2412}) == [5180, 2412]
    assert history.frequencies(4, {5180, 2412}) == []
    assert history.frequencies(1, {2412}, ['2.4']) == [2412]
    cache = (tmp_path / '.adaptive-channels.json').read_text()
    assert '02:00' not in cache and 'SSID' not in cache


def test_history_uses_cache_and_invalidates_changed_logs(tmp_path, monkeypatch):
    path = log(tmp_path, 'one', [('02:00:00:00:00:01', 2412, 'WIFI')])
    history = adaptive.History(tmp_path)
    history.load()
    original = adaptive.counts
    calls = []
    monkeypatch.setattr(adaptive, 'counts', lambda *a: calls.append(a) or original(*a))
    history.load()
    assert not calls and history.ranked == (2412,)
    cache = tmp_path / '.adaptive-channels.json'
    corrupted = json.loads(cache.read_text())
    corrupted['counts'] = [{'2412': 'broken'}]
    cache.write_text(json.dumps(corrupted))
    history.load()
    assert len(calls) == 1 and history.ranked == (2412,)
    calls.clear()
    with path.open('a') as target:
        target.write('02:00:00:00:00:02,5180,WIFI\n')
    history.load()
    assert len(calls) == 1 and set(history.ranked) == {2412, 5180}
    path.unlink()
    history.load()
    assert not history.ranked


def test_sampling_caps_and_partial_rows(tmp_path, monkeypatch):
    path = log(tmp_path, 'large', [('02:00:00:00:00:%02X' % i, 2412, 'WIFI') for i in range(20)])
    monkeypatch.setattr(adaptive, 'MAX_DEVICES', 3)
    assert adaptive.counts(path, threading.Event()) == {2412: 3}
    monkeypatch.setattr(adaptive, 'MAX_BYTES', 18)
    assert not adaptive.counts(path, threading.Event())
    stop = threading.Event()
    stop.set()
    assert not adaptive.counts(path, stop)


def test_only_recent_completed_logs_and_bounded_file_count(tmp_path, monkeypatch):
    for i in range(5):
        path = log(tmp_path, str(i), [])
        os.utime(path, (time.time() - 100 + i,) * 2)
    (tmp_path / '.quartermaster_active.wigle.csv.part').write_text('incomplete')
    monkeypatch.setattr(adaptive, 'MAX_FILES', 2)
    files = adaptive.history_files(tmp_path, threading.Event(), time.time())
    assert [f[1] for f in files] == ['quartermaster_4.wigle.csv', 'quartermaster_3.wigle.csv']


def test_corrupt_cache_and_empty_history_are_safe(tmp_path):
    (tmp_path / '.adaptive-channels.json').write_text('{broken')
    history = adaptive.History(tmp_path)
    history.start()
    history.thread.join(3)
    assert not history.thread.is_alive()
    assert not history.frequencies(1, {2412})
    assert 'No usable history' in history.detail
    assert json.loads((tmp_path / '.adaptive-channels.json').read_text())['counts'] == []


class Helper:
    def __init__(self, refuse=False):
        self.calls = []
        self.refuse = refuse

    def request(self, cmd, **options):
        self.calls.append((cmd, options))
        if cmd == 'adapters':
            return dict(adapters=[dict(interface='wlan1', freqs=[2412, 5180])])
        if self.refuse and 'freqs' in options:
            raise radio_helper.HelperError('frequency unavailable')
        return dict(text='')


def scanner(tmp_path, helper):
    result = wifi.AdapterScanner(dict(interface='wlan1', bands=['2.4', '5'], helper=helper))
    result.adaptive = adaptive.History(tmp_path)
    result.adaptive.ranked = (5975, 5180, 2412)
    return result


def test_real_scanner_alternates_full_and_supported_channels(tmp_path):
    helper = Helper()
    radio = scanner(tmp_path, helper)
    for _ in range(5):
        assert radio.scan() == []
    scans = [args for cmd, args in helper.calls if cmd == 'scan']
    assert scans == [dict(iface='wlan1'), *[dict(iface='wlan1', freqs=[5180, 2412])] * 3, dict(iface='wlan1')]
    assert radio.method == 'helper' and radio.sweeps == 5


def test_rejected_selection_falls_back_without_losing_helper(tmp_path):
    helper = Helper(refuse=True)
    radio = scanner(tmp_path, helper)
    radio.sweeps = 1
    assert radio.scan() == []
    assert radio.adaptive_disabled and radio.adapter['helper'] is helper
    assert helper.calls[-1] == ('scan', dict(iface='wlan1'))
    radio.scan()
    assert helper.calls[-1] == ('scan', dict(iface='wlan1'))


def test_adaptive_is_opt_in_and_never_requests_monitor_mode(tmp_path):
    assert config.load(tmp_path / 'missing.json')['adaptive_wardriving'] is False
    cfg = dict(adaptive_wardriving=True)
    assert radio_helper.wanted(cfg)
    deep = deepscan.DeepScan(cfg)
    deep.client = Helper()
    adapters = [dict(interface='wlan1', external=True), dict(interface='wlan0', external=False)]
    assert deep.plan_roles(adapters) == adapters
    prepared = deep.scanners(adapters)
    assert prepared[0]['helper'] is deep.client and 'helper' not in prepared[1]
    assert not deep.client.calls
