"""Compatible ordinary-scan corrections from Desktop PR #71."""
import pytest
from quartermaster import wifi


def test_edge_channels():
    assert wifi.channel_of(5935) == 2 and wifi.band_of(5935) == "6"
    assert wifi.channel_of(4920) == 184 and wifi.channel_of(5955) == 1 and wifi.channel_of(5180) == 36


def test_an_adapter_left_down_says_so_instead_of_finding_nothing(monkeypatch):
    class Result:
        def __init__(self, code, err=""):
            self.returncode, self.stdout, self.stderr = code, "", err

    ran = []

    def runner(args, **kwargs):
        ran.append(args)
        return Result(240, "command failed: Network is down (-100)")

    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/sbin/" + name)
    scanner = wifi.AdapterScanner({"interface": "wlan1"}, runner=runner)
    scanner.sleep = lambda seconds: None
    with pytest.raises(wifi.ScanUnavailable, match="switched off"):
        scanner.scan()
    assert all("nmcli" not in args for args in ran)


def test_networks_heard_between_two_sweeps_are_kept_and_placed_when_heard(monkeypatch):
    """A pause between sweeps (Power guard spacing, a failed sweep): what the radio heard in it is not thrown away."""
    now = [100.0]

    class Result:
        def __init__(self, out):
            self.returncode, self.stdout, self.stderr = 0, out, ""

    def block(mac, ago):
        return "BSS %s(on wlan1)\n\tfreq: 2437\n\tsignal: -70.00 dBm\n\tlast seen: %d ms ago\n\tSSID: n\n" % (mac, ago)

    sweeps = iter([block("00:00:00:00:00:01", 500),
                   # read 6 s later, after a 4 s pause: one heard during the pause, one in this sweep, one stale
                   block("00:00:00:00:00:02", 3000) + block("00:00:00:00:00:03", 800)
                   + block("00:00:00:00:00:04", 40000)])

    def runner(args, **kwargs):
        now[0] += 2.0                       # every sweep takes 2 s
        return Result(next(sweeps))

    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/sbin/" + name)
    scanner = wifi.AdapterScanner({"interface": "wlan1"}, runner=runner, clock=lambda: now[0])
    assert [n["bssid"] for n in scanner.scan()] == ["00:00:00:00:00:01"]
    now[0] += 4.0
    found = {n["bssid"]: n for n in scanner.scan()}
    assert set(found) == {"00:00:00:00:00:02", "00:00:00:00:00:03"}
    assert found["00:00:00:00:00:02"]["lag"] == 3.0


def test_a_read_parses_only_what_was_heard_recently():
    """A crowded dump lists hundreds of networks heard long ago: they are skipped before parsing, and nothing heard
    in the sweep is lost."""
    def block(n, ago):
        return ("BSS 00:00:00:00:%02x:%02x(on wlan1)\n\tlast seen: %d ms ago\n\tfreq: 5180\n\tsignal: -60.00 dBm\n"
                "\tSSID: n%d\n\tHT capabilities:\n\t\tRX LDPC\n\tRSN:\t * Version: 1\n\t\t * Pairwise ciphers: CCMP\n"
                "\t\t * Authentication suites: SAE\n" % (n >> 8, n & 255, ago, n))
    text = "".join(block(n, 400 if n % 5 == 0 else 20000) for n in range(500))
    kept = wifi.recent(text, 5000)
    assert kept.count("\nBSS ") + kept.startswith("BSS ") == 100
    every = [n for n in wifi.parse_iw_scan(text) if n["last_seen_ms"] <= 5000]
    assert wifi.parse_iw_scan(kept) == every and every[0]["security"] == "WPA3"
