"""The Waterfall tab: its signal processing against made-up stations, the receiver on a stand-in for rtl_tcp, the
scanner, recording and playback, the bookmarks, and the page itself."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import wave

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import bookmarks, dsp, listen, rds, receiver, recordings, sdrdemo, sdrset, sdrtools, theme
from qmdesk.core import Controller

FAKE = str(Path(__file__).resolve().parent / "fake_rtl_tcp.py")
STICK = {"usb_id": "0bda:2838", "label": "Realtek RTL2838UHIDIR", "port": "1-2"}
C = 100_000_000


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctl(tmp_path):
    controller = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    yield controller
    controller.close()
    sdrset.load({})


def until(check, seconds=8.0, app=None):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    return bool(check())


def heard(station, mode, width, offset, rate=2_400_000, seconds=2.0, noise=-50.0, **more):
    """(left, right, the demodulator) after `seconds` of a station `offset` Hz beside the middle."""
    air, front = sdrdemo.Air([station] if station else [], noise_db=noise), dsp.Front(rate)
    demod = dsp.Demod(front, mode, width, offset, **more)
    left, right = [], []
    for i in range(int(seconds * dsp.BLOCKS)):
        sound = demod.feed(front.push(dsp.from_u8(air.block(C, rate, i * front.hop, front.hop))))
        left.append(sound[0])
        right.append(sound[1])
    return np.concatenate(left), np.concatenate(right), demod


def level(sound, hz):
    """How much of a tone is in the second half of a sound."""
    part = sound[len(sound) // 2:]
    turn = np.exp(-2j * np.pi * hz * np.arange(len(part)) / dsp.AUDIO_RATE) * np.hanning(len(part))
    return abs(np.dot(part, turn)) * 4 / len(part)


# Signal processing

@pytest.mark.parametrize("mode, offset", [("am", 123_456), ("fm", -301_234), ("usb", 50_033), ("lsb", -750_007)])
def test_each_mode_hears_its_own_voice(mode, offset):
    station = sdrdemo.Station(C + offset, mode, -40)
    left, right, demod = heard(station, mode, dsp.MODES[mode][2], offset)
    tones = (700, 1500) if mode in ("usb", "lsb") else (500, 1100)
    assert np.array_equal(left, right) and all(level(left, hz) > 0.05 for hz in tones)
    assert level(left, 3300) < 0.01 and -46 < demod.power < -36


def test_the_other_sideband_and_a_neighbour_are_not_heard():
    left, _right, demod = heard(sdrdemo.Station(C + 50_000, "usb", -40), "lsb", 2_800, 50_000)
    assert demod.power < -70
    _left, _right, demod = heard(sdrdemo.Station(C + 50_000, "am", -30), "am", 8_000, 75_000)
    assert demod.power < -70


@pytest.mark.parametrize("rate", [250_000, 1_024_000, 2_048_000, 3_200_000])
def test_broadcast_fm_in_stereo_with_its_name(rate):
    offset = 300_000 if rate > 10**6 else 20_000
    station = sdrdemo.Station(C + offset, "wbfm", -20, name="DEMO FM", text="Now playing: a test", kind=5)
    left, right, demod = heard(station, "wbfm", 180_000, offset, rate, seconds=3.0)
    assert demod.has_stereo
    assert level(left, 440) > 0.15 and level(right, 660) > 0.15
    assert level(right, 440) < 0.03                     # what is sent left stays left
    info = demod.rds.info(True)
    assert (info["name"], info["text"], info["kind"], info["pi"]) == (
        "DEMO FM", "Now playing: a test", "Rock", "54A8")
    assert demod.rds.info(False)["kind"] == "Education"
    demod.retuned()
    assert demod.rds.info() == {} and not demod.has_stereo


def test_a_mono_station_and_plain_noise_are_not_called_stereo():
    for station in (sdrdemo.Station(C, "wbfm", -20, stereo=False), None):
        left, right, demod = heard(station, "wbfm", 180_000, 0, noise=-40)
        assert not demod.has_stereo and demod.rds.info() == {} and np.allclose(left, right)


def test_the_tone_under_a_two_way_radio_is_named():
    assert heard(sdrdemo.Station(C, "fm", -40, tone=141.3), "fm", 12_500, 0)[2].tone == 141.3
    assert heard(sdrdemo.Station(C, "fm", -40), "fm", 12_500, 0)[2].tone is None
    assert heard(None, "fm", 12_500, 0)[2].tone is None


def test_rds_checks_every_block():
    word = rds.block(0x54A8, "A")
    assert rds.Groups._check(word) == "A"
    assert all(rds.Groups._check(word ^ 1 << bit) is None for bit in range(26))


def test_noise_reduction_quiets_hiss():
    hiss, _r, _d = heard(None, "usb", 2_800, 50_000, seconds=3)
    clean = dsp.NoiseReduction()
    after = np.concatenate([clean(b) for b in np.split(hiss, len(hiss) // 960)])
    assert after[48_000:].std() < 0.6 * hiss[48_000:].std()


def test_the_spectrum_puts_a_station_where_it_is():
    rate, spectrum = 2_400_000, dsp.Spectrum(8192)
    air = sdrdemo.Air([sdrdemo.Station(C + 600_000, "cw", -20)], noise_db=-60)
    assert spectrum.row() is None
    spectrum.feed(dsp.from_u8(air.block(C, rate, 0, 48_000)))
    row = spectrum.row()
    assert abs((np.argmax(row) - 4096) * rate / 8192 - 600_000) < 400 and -22 < row.max() < -18
    # Drawn on fewer pixels than there are slices, the signal is still there, at its place.
    for count in (200, 799):
        small = dsp.shrink(row, 0, 8192, count)
        assert len(small) == count and small.max() == row.max() and abs(np.argmax(small) / count - 0.75) < 0.01
    # Zoomed in past the slices, and with the view hanging over the edge.
    assert dsp.shrink(row, 6100, 6200, 400).max() == pytest.approx(row.max(), abs=1.5)
    over = dsp.shrink(row, -4096, 4096, 100)
    assert (over[:49] == -200).all() and over[60] > -120


# The receiver on a stand-in for rtl_tcp

def fake_launcher(tmp_path, mode="", made=None):
    env = dict(os.environ, FAKE_RTL_TCP_LOG=str(tmp_path / "asked"), FAKE_RTL_TCP_MODE=mode)

    def launch(args, **kwargs):
        if os.path.basename(args[0]) != "rtl_tcp":
            raise OSError("no player here")
        process = subprocess.Popen([sys.executable, FAKE] + list(args[1:]), env=env, **kwargs)
        if made is not None:
            made.append(process)
        return process
    return launch


def asked(tmp_path):
    path = tmp_path / "asked"
    return [tuple(map(int, line.split())) for line in path.read_text().splitlines()] if path.exists() else []


NAMES = lambda name: name if name == "rtl_tcp" else None


def test_a_stick_is_opened_retuned_and_let_go(tmp_path):
    made = []
    stick = receiver.Stick(0, 100_800_000, 2_400_000, "28.0", 3, launcher=fake_launcher(tmp_path, made=made), which=NAMES)
    assert "-a 127.0.0.1" in " ".join(stick.command())           # never open to the network
    live = receiver.Receiver(stick, 101_100_000, "wbfm", which=NAMES)
    live.start()
    try:
        assert until(lambda: live.status()["rds"].get("name") == "NEWS 24", 12), live.status()
        assert live.status()["state"] == "running" and live.status()["stereo"] and live.power > -35
        assert "sound player" in live.status()["sound"]          # none here, and it receives all the same
        first = asked(tmp_path)
        assert (2, 2_400_000) in first and (5, 3) in first and (3, 1) in first and (4, 280) in first
        # Inside what it sees the receiver stays where it is; outside, it moves.
        live.tune(100_300_000)
        assert live.want_center == 100_800_000
        live.tune(162_550_000)
        live.set_mode("fm")
        live.set_gain("auto")
        assert until(lambda: live.center == 162_550_000 and live.power > -50), live.status()
        assert (1, 162_550_000) in asked(tmp_path) and asked(tmp_path)[-1] == (3, 0) or (3, 0) in asked(tmp_path)
        live.set_rate(1_024_000)
        assert until(lambda: live.rate == 1_024_000 and live.rows and live.rows[-1][2] == 1_024_000)
        assert until(lambda: live.power > -50) and (2, 1_024_000) in asked(tmp_path)
    finally:
        live.stop()
    assert live.state == "stopped" and made[0].poll() is not None
    assert not [t for t in threading.enumerate() if t.name.startswith("receiver-") and t.name != "receiver-words"]


@pytest.mark.parametrize("mode, words", [("busy", "busy with another program"), ("unplug", "")])
def test_a_stick_that_fails_says_why(tmp_path, mode, words):
    live = receiver.Receiver(receiver.Stick(0, C, 1_024_000, launcher=fake_launcher(tmp_path, mode), which=NAMES),
                             which=NAMES)
    live.start()
    assert until(lambda: live.state == "failed", 12)
    assert live.error and words in live.error
    live.stop()
    assert live.state == "failed"


def test_what_is_not_a_receiver_is_not_taken_for_one():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def answer():
        client, _ = server.accept()
        client.sendall(b"SSH-2.0-OpenSSH_9.9\r\n")
        time.sleep(0.5)
        client.close()
    threading.Thread(target=answer, daemon=True).start()
    live = receiver.Receiver(receiver.Net("127.0.0.1", server.getsockname()[1], C, 1_024_000), which=NAMES)
    live.start()
    assert until(lambda: live.state == "failed") and "not an rtl_tcp receiver" in live.error
    live.stop()
    server.close()


def test_a_blog_v3_goes_below_24_mhz_and_back():
    sent = []
    stick = receiver.Stick(0, 7_100_000, 1_024_000, model="v3", which=NAMES)
    stick._send = lambda command, value: sent.append((command, value))
    for hz in (7_100_000, 7_200_000, 101_000_000, 102_000_000):
        stick.tune(hz)
    assert sent == [(9, 2), (1, 7_100_000), (1, 7_200_000), (9, 0), (1, 101_000_000), (1, 102_000_000)]
    assert receiver.Stick(0, C, 1_024_000, which=NAMES).low == 24_000_000


@pytest.mark.parametrize("text, want", [("192.168.1.5", ("192.168.1.5", 1234)), ("pi.local:5000", ("pi.local", 5000)),
                                        ("rtl_tcp://10.0.0.2:99/", ("10.0.0.2", 99)), ("", None), ("a b:1", None),
                                        ("host:x", None), ("host:70000", None)])
def test_addresses(text, want):
    if want is None:
        with pytest.raises(ValueError):
            receiver.host_port(text)
    else:
        assert receiver.host_port(text) == want


def test_falling_behind_drops_whole_samples():
    class Fast(sdrdemo.Source):
        def read(self):
            time.sleep(0.001)
            return b"\x10\xf0" * 50_001 + b"" if not self.closed else b""
    live = receiver.Receiver(Fast(C, 250_000), which=NAMES)
    seen = []
    live.source.decode = lambda raw: (seen.append(raw), dsp.from_u8(raw))[1]
    live.start()
    assert until(lambda: live.lost > 0 and len(seen) > 20)
    live.stop()
    assert all(raw[::2] == b"\x10" * (len(raw) // 2) for raw in seen) and live.status()["behind"]


# Scanning

def test_a_scan_stops_on_a_voice_and_goes_on():
    stations = [sdrdemo.Station(119.1e6, "am", -35), sdrdemo.Station(127.85e6, "am", -35)]
    live = receiver.Receiver(sdrdemo.Source(C, 2_400_000, sdrdemo.Air(stations)), which=NAMES)
    live.start()
    try:
        assert live.scan(bookmarks.channels(118e6, 137e6, 25_000, "am", 8_000), 12, 1) == ""
        assert until(lambda: live.scanner.held is not None)
        assert live.vfo == 119_100_000 and live.mode == "am"
        assert until(lambda: live.open and live.power > -45)
        live.scanner.ask = "lock"
        assert until(lambda: live.vfo == 127_850_000 and live.scanner.held is not None)
        assert [row["hz"] for row in live.scanner.log] == [119_100_000, 127_850_000]
        live.scanner.ask = "skip"
        assert until(lambda: len(live.scanner.log) == 3)
        assert live.scanner.log[-1]["hz"] == 127_850_000            # the locked one is passed over
        assert live.scan([(5_000_000_000, "am", 8_000, "")]) != ""
    finally:
        live.stop()


def test_a_scan_goes_on_from_a_signal_that_never_ends():
    channels = [(120_000_000, "am", 8_000, ""), (120_500_000, "am", 8_000, "")]
    scanner = receiver.Scanner(channels, 12, 1, longest=10)
    scanner.plan(2_400_000)
    now, on = 100.0, {120_000_000: 40.0}

    def run(seconds, loud):
        nonlocal now
        end = now + seconds
        while now < end:
            now += 0.04
            row = np.full(8192, -80.0, dtype=np.float32)
            for hz, over in on.items():
                row[int(4096 + (hz - scanner.center()) / (2_400_000 / 8192))] += over
            if scanner.step(row, scanner.center(), now) is not None:
                scanner.hear(loud, now)
    run(3, 0.01)
    assert scanner.held == 0
    run(2, 0.01)                                # a carrier with nothing on it, such as the stick's own clock
    assert scanner.held is None and scanner.log[-1]["why"] == "nothing on it"
    on[120_500_000] = 30.0
    run(8, 0.2)
    assert scanner.held == 1                    # someone who speaks is heard longer
    run(5, 0.2)
    assert scanner.held is None and scanner.log[-1]["why"] == "still on" and len(scanner.log) == 2
    del on[120_000_000]
    run(1, 0.2)
    on[120_000_000] = 40.0
    run(1, 0.2)
    assert scanner.held == 0                    # it had ended, so this is a new one
    scanner.longest = None
    run(60, 0.2)
    assert scanner.held == 0 and len(scanner.log) == 3


def test_a_carrier_with_nothing_on_it_is_told_from_a_voice():
    voice = sdrdemo.Station(119.1e6, "am", -35)
    carrier = sdrdemo.Station(119.6e6, "carrier", -35)
    live = receiver.Receiver(sdrdemo.Source(C, 2_400_000, sdrdemo.Air([voice, carrier])), which=NAMES)
    live.start()
    try:
        assert live.scan([(119_100_000, "am", 8_000, "")], 12, 1) == ""
        assert until(lambda: live.scanner.held is not None)
        time.sleep(0.5)
        assert live.scanner.said > live.scanner.since
        assert live.scan([(119_600_000, "am", 8_000, "")], 12, 1) == ""
        live.scanner.SILENT = 0.5
        assert until(lambda: live.scanner.log and live.scanner.log[-1].get("why") == "nothing on it")
    finally:
        live.stop()


def test_a_narrower_view_keeps_the_station():
    live = receiver.Receiver(sdrdemo.Source(C, 2_400_000, sdrdemo.Air([sdrdemo.Station(C + 300_000, "wbfm", -20)])),
                             C + 300_000, "wbfm", which=NAMES)
    live.start()
    try:
        assert until(lambda: live.power > -40)
        live.set_rate(250_000)
        assert until(lambda: live.rate == 250_000 and abs(live.vfo - live.center) < 40_000 and live.power > -40)
        assert live.vfo == C + 300_000
    finally:
        live.stop()


def test_a_name_that_changes_is_never_a_mix():
    groups, shown = rds.Groups(), set()
    names = ["BIG 100 ", "TAYLOR S", "NOW PLAY"]

    def send(name, parts=range(4)):
        for at in parts:
            groups._group([0x1822, at, 0, ord(name[at * 2]) << 8 | ord(name[at * 2 + 1])])
            shown.add(groups.name)
    send(names[0], [2, 3])
    for name in names:
        for parts in (range(4), [0, 1, 3], range(4), range(4), [0, 1]):
            send(name, parts)
    assert shown == {""} | {name.strip() for name in names}


def test_scan_windows_hold_every_channel_once():
    scanner = receiver.Scanner(bookmarks.channels(118e6, 136.975e6, 25_000, "am", 8_000))
    scanner.plan(2_400_000)
    assert len(scanner.windows) == 10
    covered = [i for _c, first, end in scanner.windows for i in range(first, end)]
    assert covered == list(range(len(scanner.channels)))
    for center, first, end in scanner.windows:
        assert all(abs(scanner.channels[i][0] - center) < 1_200_000 for i in range(first, end))
    for bad in ((137e6, 118e6, 25e3), (118e6, 137e6, 10), (24e6, 1766e6, 1000)):
        with pytest.raises(ValueError):
            bookmarks.channels(*bad, "am", 8_000)


# Recording and playing back

def test_everything_is_recorded_and_played_again(tmp_path):
    live = receiver.Receiver(sdrdemo.Source(100_800_000, 1_024_000), 101_100_000, "wbfm", which=NAMES)
    live.start()
    assert until(lambda: live.power > -40)
    sound, iq = live.record(tmp_path / "out"), live.record_iq(tmp_path / "out")
    time.sleep(2.2)
    assert live.stop_recording() == sound and live.stop_iq() == iq
    live.stop()
    with wave.open(str(sound)) as f:
        assert (f.getnchannels(), f.getframerate()) == (2, 48_000) and f.getnframes() > 60_000
    with wave.open(str(iq)) as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (2, 2, 1_024_000)
    assert "100800000Hz" in iq.name
    again = receiver.Recording(iq)
    assert again.center == 100_800_000 and again.low == 100_288_000
    live = receiver.Receiver(again, 101_100_000, "wbfm", which=NAMES)
    live.start()
    try:
        assert until(lambda: live.status()["rds"].get("name") == "NEWS 24", 15)      # round and round
        live.tune(150_000_000)
        assert live.want_center == 100_800_000 and live.vfo == 101_312_000           # it holds no more than it holds
    finally:
        live.stop()
    assert again.file.getfp() is None and again.read() == b"" and not again.error    # let go of, so it can be deleted
    with pytest.raises(ValueError, match="sound file"):
        receiver.Recording(sound)
    (tmp_path / "x.wav").write_bytes(b"nothing")
    with pytest.raises(ValueError):
        receiver.Recording(tmp_path / "x.wav")


def test_silence_can_be_left_out_of_a_recording(tmp_path):
    live = receiver.Receiver(sdrdemo.Source(C, 1_024_000, sdrdemo.Air([])), C, "fm", squelch=-30, which=NAMES)
    live.only_open = True
    live.start()
    path = live.record(tmp_path)
    assert until(lambda: live.power > -119) and not live.open
    time.sleep(0.3)
    assert path.exists() and live.stop_recording() is None and not path.exists()     # nothing heard, nothing kept
    live.stop()


def test_each_signal_can_have_a_file_of_its_own(tmp_path):
    live = receiver.Receiver(sdrdemo.Source(C, 1_024_000, sdrdemo.Air([])), C, "fm", squelch=-30, which=NAMES)
    live.split, begun = True, []
    live.began = lambda path, hz, mode: begun.append((path.name, hz, mode))
    assert live.record(tmp_path) == tmp_path == live.recording
    sound = (np.full(960, 0.2, np.float32),) * 2

    def play(hz, blocks, quiet=0):
        live.vfo = hz
        for heard in [sound] * blocks + [None] * quiet:
            live._hear(heard, None)
    play(C, 50, 25)                             # a pause for breath is still the same signal
    play(C, 50, 100)
    play(C + 25_000, 5, 100)                    # a click is not kept
    play(C + 50_000, 40)
    play(C + 75_000, 40)                        # straight on to the next channel
    assert live.status()["recorded"] == 3 and live.recording.name.startswith("listen_")
    assert live.stop_recording() == tmp_path and live.recording is None and live.made == 3
    files = {recordings.in_name(p.name)[0]: recordings.look(p)["seconds"] for p in tmp_path.glob("*.wav")}
    # The hiss before the squelch shuts is left out, unless the signal was still there at the end.
    assert files == pytest.approx({C: 1.8, C + 50_000: 0.8, C + 75_000: 0.8})
    assert [hz for _name, hz, _mode in begun] == [C, C + 25_000, C + 50_000, C + 75_000]
    live.record(tmp_path)
    assert live.stop_recording() is None


def test_recording_stops_before_the_disk_is_full(tmp_path, monkeypatch):
    monkeypatch.setattr(receiver.shutil, "disk_usage", lambda _p: type("Disk", (), {"free": 10**8})())
    live = receiver.Receiver(sdrdemo.Source(C, 1_024_000), which=NAMES)
    with pytest.raises(OSError, match="1 GB"):
        live.record_iq(tmp_path)
    assert live.iq is None and not list(tmp_path.glob("*.wav"))


# Bookmarks

def test_bookmarks_are_kept_and_carried_to_and_from_sdrpp(tmp_path):
    path = tmp_path / "marks.json"
    marks = bookmarks.Bookmarks(path)
    count = len(marks.items)
    assert count > 30 and marks.add(name="  Tower ", hz=119.1e6, mode="am")["name"] == "Tower"
    assert marks.add(name="", hz=1) is None and marks.add(name="x", hz=float("nan")) is None
    assert len(bookmarks.Bookmarks(path).items) == count + 1
    assert marks.at(119_100_400, 1_000)["name"] == "Tower" and marks.at(119.2e6, 1_000) is None
    out = tmp_path / "out.json"
    assert marks.write_sdrpp(out) == count + 1
    assert json.loads(out.read_text())["bookmarks"]["Tower"] == {"bandwidth": 8000.0, "frequency": 119.1e6, "mode": 2}
    theirs = tmp_path / "frequency_manager_config.json"
    theirs.write_text(json.dumps({"lists": {"Rail": {"bookmarks": {
        "Yard": {"bandwidth": 12500.0, "frequency": 160.5e6, "mode": 0}, "Odd": {"mode": 99}, "Bad": 3}}}}))
    assert marks.take_sdrpp(theirs) == 1 and marks.take_sdrpp(theirs) == 1
    assert [m["group"] for m in marks.items if m["name"] == "Yard"] == ["Rail"]
    for text in ("[]", "{}", "no"):
        theirs.write_text(text)
        with pytest.raises(ValueError):
            marks.take_sdrpp(theirs)
    path.write_text("{broken")
    broken = bookmarks.Bookmarks(path)
    broken.add(name="New", hz=1e8)
    assert path.with_suffix(".broken.json").read_text() == "{broken"      # never thrown away


def test_bands_are_in_order_and_named():
    assert all(a[0] < a[1] for a in bookmarks.BANDS)
    assert all(a[1] <= b[0] for a, b in zip(bookmarks.BANDS, bookmarks.BANDS[1:]))
    assert bookmarks.band_at(121.5e6)[3] == "am" and bookmarks.band_at(101.1e6)[3] == "wbfm"
    assert bookmarks.band_at(112e6)[2] == "Air navigation" and bookmarks.band_at(140e6) is None


# Who gets the stick

def real(ctl, monkeypatch, sticks=1):
    ctl.demo = False
    rows = [dict(STICK, port="1-%d" % i) for i in range(sticks)]
    monkeypatch.setattr(ctl, "sensor_dongles", lambda: rows)
    monkeypatch.setattr(sdrtools, "bias_on", lambda *a, **k: False)
    return rows


def test_the_waterfall_and_radio_take_turns_on_one_stick(ctl, tmp_path, monkeypatch):
    rows = real(ctl, monkeypatch)
    kwargs = {"launcher": fake_launcher(tmp_path), "which": NAMES}
    assert "rtl_tcp is missing" in ctl.start_receiver(C, 1_024_000, launcher=kwargs["launcher"], which=lambda n: None)
    assert ctl.start_receiver(C, 1_024_000, **kwargs) == ""
    assert until(lambda: ctl.receiver.state == "running")
    assert "Waterfall is using it" in sdrtools.summary(ctl) and sdrtools.uses(ctl) == {0: "Waterfall"}
    index, why = sdrtools.claim(ctl, sdrtools.RADIO)
    assert (index, why) == (0, "") and not ctl.receiving() and "Waterfall stopped" in ctl.stick_notes[-1]
    # Stopped by hand, it lets go on a thread: whoever wants the stick meanwhile waits for that.
    assert ctl.start_receiver(C, 1_024_000, **kwargs) == "" and until(lambda: ctl.receiver.state == "running")
    process = ctl.receiver.source.process
    ctl.stop_receiver()
    assert not ctl.receiving() and sdrtools.claim(ctl, sdrtools.SPECTRUM)[0] == 0 and process.poll() is not None
    # Pulled out while it runs.
    assert ctl.start_receiver(C, 1_024_000, **kwargs) == "" and until(lambda: ctl.receiver.state == "running")
    rows.clear()
    assert sdrtools.watch(ctl) and ctl.receiver.state == "failed" and "unplugged" in ctl.receiver.error
    assert ctl.start_receiver(C, 1_024_000, **kwargs) == sdrtools.NO_STICK
    # Below 24 MHz only a stick that hears there will do; a stick elsewhere needs none here.
    rows.append(dict(STICK))
    assert ctl.start_receiver(7_000_000, 1_024_000, **kwargs) == listen.NO_HF
    assert "address" in ctl.start_receiver(C, 1_024_000, address="not an address", **kwargs)


def test_a_wardrive_takes_the_stick_back(ctl, tmp_path, monkeypatch):
    real(ctl, monkeypatch)
    assert ctl.start_receiver(C, 1_024_000, launcher=fake_launcher(tmp_path), which=NAMES) == ""
    assert sdrtools.clear_first_stick(ctl) and not ctl.receiving() and "wardrive" in ctl.receiver_note


def test_correction_reaches_a_running_receiver(ctl):
    assert ctl.start_receiver(C, 1_024_000) == ""
    ctl.set_sdr("sdr_ppm", 12)
    assert until(lambda: ("ppm", 12) in ctl.receiver.source.sent)


# The page

@pytest.fixture
def page(app, ctl):
    from qmdesk.window import MainWindow
    app.setStyleSheet(theme.STYLE)
    w = MainWindow(ctl, splash=False)
    w.resize(1100, 700)
    w.show()
    w.open_page("Waterfall")
    app.processEvents()
    page = w.pages["Waterfall"]
    yield page
    ctl.stop_receiver(wait=True)
    w.close()
    app.setStyleSheet("")


def running(page, app):
    page.start()
    assert until(lambda: len(page.scope.rows) > 5, app=app)
    return page.ctl.receiver


def test_a_click_a_drag_and_the_wheel_tune(page, app):
    live = running(page, app)
    scope = page.scope
    assert live.watched and page.hz == 101_100_000 and page.dial.hz == 101_100_000
    chart, scale, _bands, fall = scope.areas()

    def at(hz, y=None):
        return QPoint(round(scope.x_of(hz)), round(y if y is not None else fall.center().y()))
    QTest.mouseClick(scope, Qt.MouseButton.LeftButton, pos=at(100_330_000))
    assert page.hz == live.vfo == 100_300_000                   # snapped to the step
    left, right = scope.channel()
    QTest.mousePress(scope, Qt.MouseButton.LeftButton, pos=QPoint(round(right), round(chart.center().y())))
    QTest.mouseMove(scope, QPoint(round(right + 20), round(chart.center().y())))
    QTest.mouseRelease(scope, Qt.MouseButton.LeftButton, pos=QPoint(round(right + 20), round(chart.center().y())))
    assert page.width_hz > 190_000 and page.hz == 100_300_000 and live.width == page.width_hz
    # The scale, pulled past the end: the receiver moves, and the tuned channel stays in what it hears.
    before = live.want_center
    y = scale.center().y()
    QTest.mousePress(scope, Qt.MouseButton.LeftButton, pos=QPoint(600, round(y)))
    QTest.mouseMove(scope, QPoint(200, round(y)))
    QTest.mouseRelease(scope, Qt.MouseButton.LeftButton, pos=QPoint(200, round(y)))
    assert live.want_center > before and abs(page.hz - live.want_center) <= live.rate * 0.46 + 1
    assert until(lambda: scope.center == live.want_center, app=app)
    QTest.keyClick(scope, Qt.Key.Key_Right)
    assert page.hz % 100_000 == 0


def test_zoom_keeps_the_place_and_the_picture(page, app):
    running(page, app)
    scope = page.scope
    x = scope.x_of(101_100_000)
    scope.set_zoom(8, 101_100_000)
    assert scope.zoom == pytest.approx(8) and scope.x_of(101_100_000) == pytest.approx(x, abs=1)
    assert page.zoom_value.text().startswith("8")
    scope.grab()
    count = len(scope.rows)
    assert until(lambda: len(scope.rows) > count + 3, app=app)
    grown, head = scope._cells.copy(), scope._head
    scope._key = None
    scope._fill()                               # drawn one line at a time, or all at once: the same picture
    assert np.array_equal(np.roll(grown, -head, axis=0), scope._cells)
    scope.set_zoom(0.1)
    assert scope.zoom == pytest.approx(1)
    # Two fingers.
    scope.touched([QPointF(300, 200), QPointF(400, 200)])
    middle = scope.hz_at(350)
    hz = page.hz
    scope.touched([QPointF(250, 200), QPointF(450, 200)])
    assert scope.zoom == pytest.approx(2, rel=0.01) and scope.hz_at(350) == pytest.approx(middle, abs=2_000)
    scope.touched([QPointF(250, 200)])
    scope.touched([])
    assert page.hz == hz                        # a pinch never tunes


def test_the_dial_turns_types_and_picks_the_mode(page, app):
    dial = page.dial
    dial.turn(6, 1)
    assert page.hz == 102_100_000
    x = next(x for n, x in dial.places() if n == 5) + dial.digit // 2
    QTest.mouseClick(dial, Qt.MouseButton.LeftButton, pos=QPoint(x, 4))
    QTest.mouseClick(dial, Qt.MouseButton.LeftButton, pos=QPoint(x, dial.height() - 4))
    assert page.hz == 102_100_000
    page.type_frequency()
    page.edit.setText("121.5")
    QTest.keyClick(page.edit, Qt.Key.Key_Return)
    assert (page.hz, page.mode, page.width_hz) == (121_500_000, "am", 8_000) and not dial.isHidden()
    page._typed("99")
    assert page.hz == 121_500_000               # nothing was being typed
    page.type_frequency()
    page._typed("nonsense")
    assert page.hz == 121_500_000 and not dial.isHidden()
    page.auto_mode.setChecked(False)
    page.tune(101_100_000)
    assert page.mode == "am"
    page.set_mode("wbfm")
    page.stop()
    assert page.ctl.prefs["rx_hz"] == 101_100_000 and page.ctl.prefs["rx_mode"] == "wbfm"


def test_scan_bookmarks_and_recording_from_the_page(page, app, ctl):
    page.scan_what.setCurrentIndex(page.scan_what.findData("airband"))
    page.start_scan()
    assert ctl.receiving() and ctl.receiver.scanner is not None
    assert until(lambda: page.heard.count() > 0 and page.mode == "am", 20, app)
    page.refresh()
    assert page.b_scan.text() == "Stop scan" and page.b_skip.isEnabled()
    page.dial.turn(6, 1)                        # a hand on the dial ends it
    assert ctl.receiver.scanner is None
    page.refresh()
    assert page.b_scan.text() == "Start scan"
    count = page.list.count()
    page.keep_name.setText("Tower")
    page.keep()
    assert page.list.count() == count + 1 and page.marks.at(page.hz, 10)["name"] == "Tower"
    page.search.setText("tower am")
    assert page.list.count() == 1
    page.list.setCurrentRow(0)
    page.forget()
    assert page.marks.at(page.hz, 10) is None
    page.toggle_sound()
    page.toggle_iq()
    page.refresh()
    assert page.b_sound.text() == page.b_iq.text() == "Stop recording"
    assert until(lambda: ctl.receiver.iq.bytes > 2_000_000, app=app)
    page.toggle_sound()
    page.toggle_iq()
    page.open_section("Record")
    assert page.files.count() == 1
    page.files.setCurrentRow(0)
    page.play_picked()
    assert until(lambda: ctl.receiving() and ctl.receiver.source.fixed and len(page.scope.rows) > 3, app=app)
    assert page.scope.fixed and until(lambda: page.state.text() == "Playing", app=app)
    own = page.scan_what.findData("own")
    page.scan_what.setCurrentIndex(own)
    page._scan_picked()
    with pytest.raises(ValueError):
        page.scan_channels()


def test_out_of_sight_only_the_sound_goes_on(page, app, ctl):
    live = running(page, app)
    page.window().open_page("Wardrive")
    app.processEvents()
    assert not live.watched and not page.timer.isActive() and ctl.receiving()
    page.window().open_page("Waterfall")
    app.processEvents()
    assert live.watched and page.timer.isActive()


def test_spectrum_hands_a_signal_to_the_waterfall(page, app, ctl):
    w = page.window()
    assert ctl.start_spectrum(88_000_000, 108_000_000, band="fm") == ""
    w.pages["Spectrum"].marker = 99_512_000.0
    w.pages["Spectrum"].open_waterfall()
    assert not ctl.scanning_spectrum() and ctl.receiving()
    assert w.pages["RTL-SDR"].current == "Waterfall" and (page.hz, page.mode) == (99_500_000, "wbfm")


@pytest.mark.linux_fonts
def test_every_section_fits_every_shape_while_it_runs(page, app):
    from test_rotation import SIZES, overflow
    w = page.window()
    running(page, app)
    page.tune(101_100_000)
    for size in dict.fromkeys(SIZES):
        w.resize(*size)
        for _ in range(3):
            app.processEvents()
        for name in page.sections:
            page.open_section(name)
            page.refresh()
            for _ in range(2):
                app.processEvents()
            assert w.width() == size[0] and page.minimumSizeHint().width() <= page.width(), (name, size)
            assert not overflow(page), (name, size, overflow(page)[:5])
            assert not overflow(w.topbar), (name, size)
            assert page.scope.height() >= 120, (name, size, page.scope.height())


def test_a_frame_is_quick(page, app):
    """The picture is drawn 25 times a second beside everything else."""
    running(page, app)
    scope = page.scope
    row = np.full(8192, -80.0, dtype=np.float32)
    scope.add([(scope.center, scope.rate, row)] * 400)
    scope.grab()
    began = time.perf_counter()
    for _ in range(10):
        scope.add([(scope.center, scope.rate, row)])
        scope.grab()
    assert (time.perf_counter() - began) / 10 < 0.06
