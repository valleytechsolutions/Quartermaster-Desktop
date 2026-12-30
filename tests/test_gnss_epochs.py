"""GPS stream recovery and joining, without serial hardware or network services."""
from collections import deque

import pytest

from quartermaster import gnss
from qmdesk import meshtasticgps, rtkgps


def gga(clock="123519.125", quality=1, talker="GN"):
    return rtkgps.command(f"{talker}GGA,{clock},4807.038,N,01131.000,E,{quality},20,0.9,545.4,M,46.9,M,,")


def rmc(clock="123519.125", date="230394", valid="A", talker="GN"):
    return rtkgps.command(f"{talker}RMC,{clock},{valid},4807.038,N,01131.000,E,2.4,84.4,{date},,,A")


def feed(gps, line, now):
    value = gnss.nmea_fix(line)
    assert value is not None
    gps.update(value, now=now)
    return gps.snapshot(now)


@pytest.mark.parametrize("reverse", [False, True])
def test_split_epoch_keeps_fractional_utc_speed_and_heights_in_both_orders(reverse):
    gps = gnss.GPS(power=False)
    lines = [gga(), rmc()] if reverse else [rmc(), gga()]
    feed(gps, lines[0], 100)
    fix = feed(gps, lines[1], 100.1)
    assert fix["valid"]
    assert fix["utc"] == "1994-03-23T12:35:19.125000+00:00"
    assert fix["speed"] == pytest.approx(2.4 * 0.514444)
    assert fix["altMSL"] == 545.4 and fix["altHAE"] == pytest.approx(592.3)
    assert fix["quality"] == 1 and fix["satellites"] == 20


def test_speed_is_only_joined_to_the_exact_epoch_and_expires():
    gps = gnss.GPS(power=False)
    feed(gps, rmc(), 100)
    fix = feed(gps, gga("123519.225"), 100.1)
    assert fix["utc"].endswith("19.225000+00:00") and "speed" not in fix
    fix = feed(gps, gga(), 100 + gnss.SPLIT_SECONDS + 0.1)
    assert "utc" in fix and "speed" not in fix


@pytest.mark.parametrize("rmc_clock,date,gga_clock,expected", [
    ("235959.900", "311226", "000000.100", "2027-01-01T00:00:00.100000+00:00"),
    ("000000.100", "010127", "235959.900", "2026-12-31T23:59:59.900000+00:00"),
    ("235959.900", "280224", "000000.100", "2024-02-29T00:00:00.100000+00:00"),
])
def test_gga_date_rollover_preserves_fractional_time(rmc_clock, date, gga_clock, expected):
    gps = gnss.GPS(power=False)
    feed(gps, rmc(rmc_clock, date), 100)
    fix = feed(gps, gga(gga_clock), 100.2)
    assert fix["utc"] == expected and "speed" not in fix


def test_fresh_gga_stream_carries_date_but_a_gap_expires_the_anchor():
    gps = gnss.GPS(power=False)
    feed(gps, rmc("235950.000", "311226"), 100)
    assert feed(gps, gga("235959.000"), 109)["utc"].startswith("2026-12-31")
    assert feed(gps, gga("000008.000"), 118)["utc"].startswith("2027-01-01")
    fix = feed(gps, gga("000019.000"), 129)
    assert fix["valid"] and "utc" not in fix and "speed" not in fix
    assert not gps.snapshot(140)["valid"]


@pytest.mark.parametrize("invalid", [rmc(valid="V"), gga(quality=0)])
def test_invalid_epoch_drops_joined_state_and_old_rtk_metadata(invalid):
    gps = gnss.GPS(power=False)
    feed(gps, gga(quality=4), 100)
    feed(gps, rmc(), 100.1)
    told = gps.told()
    assert not feed(gps, invalid, 100.2)["valid"]
    assert gps.told() == told
    fix = feed(gps, gga(), 100.3)
    assert fix["valid"] and "utc" not in fix and "speed" not in fix
    assert fix["quality"] == 1
    # A valid RMC after an invalid GGA must not retain a contradictory "No fix" quality.
    feed(gps, gga(quality=0), 100.4)
    fix = feed(gps, rmc(), 100.5)
    assert fix["valid"] and fix["fix_quality"] == "GNSS fix" and "altMSL" not in fix


@pytest.mark.parametrize("factory", [meshtasticgps.GPS, rtkgps.GPS])
def test_source_change_does_not_carry_date_speed_or_metadata(factory):
    gps = factory("auto", power=False)
    feed(gps, rmc(), 100)
    feed(gps, gga(quality=4), 100.1)
    gps.select("off")
    assert gps.told() is None and not gps.snapshot(100.2)["valid"]
    gps.select("auto")
    fix = feed(gps, gga(), 100.3)
    assert "utc" not in fix and "speed" not in fix and fix["quality"] == 1


def test_serial_close_invalidates_join_state():
    gps = rtkgps.GPS(power=False)
    feed(gps, rmc(), 100)
    gps.serial_closed()
    fix = feed(gps, gga(), 101)
    assert "utc" not in fix and "speed" not in fix


def test_in_flight_report_cannot_repopulate_a_deselected_source():
    gps = rtkgps.GPS("auto", power=False)
    report = gnss.nmea_fix(gga(quality=4))
    gps.select("off")
    gps.update(report, now=100, selected_mode="auto")
    fix = gps.snapshot(100)
    assert not fix["valid"] and "satellites" not in fix and "quality" not in fix
    gps.select("gpsd")
    gps.update({"class": "TPV", "mode": 2, "epx": 1}, now=101, selected_mode="auto")
    assert not gps._extra and gps.told() is None


@pytest.mark.parametrize("line", [gga(talker="BD"), rmc(talker="BD"),
    rtkgps.command("BDGST,123519.125,0.1,0.2,0.3,0.4,0.5,0.6,0.7")])
def test_legacy_beidou_talker_is_accepted_with_valid_checksum(line):
    assert gnss.nmea_fix(line) is not None
    assert gnss.nmea_fix(line[:-4] + b"00\r\n") is None


@pytest.mark.parametrize("clock", ["246000", "123560", "-12345", "123519.1234567"])
def test_bad_gga_clock_never_invents_a_timestamp(clock):
    gps = gnss.GPS(power=False)
    feed(gps, rmc(), 100)
    fix = feed(gps, gga(clock), 100.1)
    assert fix["valid"] and "utc" not in fix


class Port:
    def __init__(self, chunks):
        self.chunks = deque(chunks)
        self.reads = []

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, count):
        self.reads.append(count)
        return self.chunks.popleft() if self.chunks else b""


def test_line_reader_keeps_partial_sentence_and_batches_complete_lines():
    first, second = gga(), rmc()
    port = Port([first[:30], b"", first[30:] + second])
    reader = gnss.LineReader(port)
    assert reader.line() == b""
    assert reader.line() == first
    reads = len(port.reads)
    assert reader.line() == second and len(port.reads) == reads


@pytest.mark.parametrize("leading", [b"", b"noise"])
def test_line_reader_recovers_interrupted_sentence(leading):
    line = gga()
    reader = gnss.LineReader(Port([b"$GNRMC,partial", b"", leading + line]))
    assert reader.line() == b""
    assert reader.line() == line


def test_line_reader_returns_during_continuous_slow_input(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(gnss.time, "monotonic", lambda: clock[0])

    class SlowPort:
        in_waiting = 1

        def read(self, count):
            clock[0] += 0.1
            return b"x"

    reader = gnss.LineReader(SlowPort(), timeout=0.5)
    assert reader.line() == b"" and clock[0] == pytest.approx(0.5)
    assert len(reader.buffer) == 5  # control returns long before LINE_MAX bytes arrive


def test_line_reader_bounds_noise_and_serial_read_sizes():
    port = Port([b"x" * gnss.CHUNK_MAX])
    reader = gnss.LineReader(port)
    assert len(reader.line()) == gnss.LINE_MAX
    assert port.reads == [gnss.CHUNK_MAX]


def test_no_fix_report_rate_is_not_described_as_position_updates(monkeypatch):
    gps = rtkgps.GPS("auto", power=False)
    clock = [100.0]
    monkeypatch.setattr(rtkgps.time, "monotonic", lambda: clock[0])
    for _ in range(3):
        line = gga(quality=0)
        gps.serial_received(None, {}, 460800, line, gnss.nmea_fix(line))
        clock[0] += 0.1
    words = rtkgps.description(gps.snapshot())
    assert "GNSS reports/s" in words and "position updates/s" not in words
    assert "No fresh GPS fix" in words
    gps.select("off")
    assert gps.current_gga() is None and gps.snapshot()["receiver"] == {}
