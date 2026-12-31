"""Aircraft heard with dump1090 when it is installed, a decoder that is not held back, and frames with one bit
wrong mended (qmdesk/adsbfit.py). Checked against frames from the ADS-B reference ("The 1090 MHz Riddle")."""

import math
import random
import shutil
import subprocess

import pytest

from quartermaster import adsb, modes
from qmdesk import adsbfit, enginefit, sdrset

KLM = bytes.fromhex("8D4840D6202CC371C32CE0576098")             # KLM1023, identification
EVEN = bytes.fromhex("8D40621D58C382D690C8AC2863A7")            # one plane's two position halves
ODD = bytes.fromhex("8D40621D58C386435CC412692AD6")
HELP = "--device-index <index>  Select RTL device\n--raw  Show only messages hex values\n--fix  Enable fixing\n"


@pytest.fixture(autouse=True)
def fresh():
    enginefit.apply()
    adsbfit.forget()
    sdrset.load({})
    yield
    adsbfit.forget()
    sdrset.load({})


def flip(data, bit):
    out = bytearray(data)
    out[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(out)


class Ran:
    def __init__(self, text):
        self.stdout, self.stderr = text, ""


def runner_for(texts):
    return lambda argv, **kw: Ran(texts.get(argv[0], ""))


def test_a_frame_with_one_bit_wrong_is_mended_and_one_with_two_is_not():
    assert modes.syndrome(KLM) == 0 and adsbfit.mend(KLM) is None          # nothing to mend
    for bit in (5, 40, 87, 111):
        assert adsbfit.mend(flip(KLM, bit)) == KLM
    assert adsbfit.mend(flip(flip(KLM, 40), 41)) is None
    assert adsbfit.mend(flip(KLM, 2)) is None                                # the kind of frame is never changed
    assert adsbfit.mend(KLM[:7]) is None                                     # short frames are left alone


def test_the_engines_decoder_places_a_plane_from_mended_frames():
    d = modes.Decoder()
    before = adsbfit.fixed[0]
    for t, data in enumerate((flip(EVEN, 60), ODD, flip(ODD, 100), EVEN)):
        d.frame(data, float(t))
    plane = d.planes[0x40621D]
    assert plane.good == 4 and adsbfit.fixed[0] - before == 2
    assert plane.placed and plane.lat == pytest.approx(52.257, abs=0.01) and plane.lon == pytest.approx(3.919, abs=0.03)


def test_dump1090_is_used_when_installed_and_rtl_adsb_otherwise():
    paths = {"dump1090-mutability": "/usr/bin/dump1090-mutability", "rtl_adsb": "/usr/bin/rtl_adsb"}
    which = paths.get
    real = subprocess.run
    subprocess.run = runner_for({"/usr/bin/dump1090-mutability": HELP})
    try:
        assert adsb.find_rtl_adsb(which) == "/usr/bin/dump1090-mutability"
        assert adsbfit.program_words(which) == "dump1090-mutability"
        sdrset.load({"sdr_bias_tee": True})                                   # dump1090 cannot switch it on
        assert adsb.find_rtl_adsb(which) == "/usr/bin/rtl_adsb"
        sdrset.load({"sky_decoder": "rtl_adsb"})                              # picked on the Stick tab
        assert adsb.find_rtl_adsb(which) == "/usr/bin/rtl_adsb"
        sdrset.load({})
        adsbfit.forget()
        subprocess.run = runner_for({})                                       # a dump1090 that cannot print frames
        assert adsb.find_rtl_adsb(which) == "/usr/bin/rtl_adsb"
    finally:
        subprocess.run = real


def test_dump1090s_command_line_carries_the_stick_settings_and_nothing_holds_it_back(monkeypatch):
    monkeypatch.setattr(adsbfit, "WINDOWS", False)  # POSIX launch-helper contract
    adsbfit._help["/usr/bin/dump1090-mutability"] = HELP
    monkeypatch.setattr(adsbfit, "_line_buffered", lambda which=None: ["/usr/bin/stdbuf", "-oL"])
    sdrset.load({"adsb_gain": "max", "sdr_ppm": 38})
    argv = adsb.rtl_command("/usr/bin/dump1090-mutability", ["/usr/bin/setpriv", "--pdeathsig", "TERM"])
    assert argv == ["/usr/bin/setpriv", "--pdeathsig", "TERM", "/usr/bin/stdbuf", "-oL", "/usr/bin/dump1090-mutability",
                    "--device-index", "0", "--raw", "--fix", "--gain", sdrset.MAX_GAIN, "--ppm", "38"]
    sdrset.load({"adsb_gain": "auto"})
    assert adsb.rtl_command("/usr/bin/dump1090-mutability")[-2:] == ["--gain", "-10"]
    # rtl_adsb keeps its own options.
    assert adsb.rtl_command("/usr/bin/rtl_adsb")[:4] == ["/usr/bin/rtl_adsb", "-d", "0", "-S"]
    # Ends with the app, at normal priority, on any CPU.
    assert adsb.calm(3, {"setpriv": "/usr/bin/setpriv", "nice": "/usr/bin/nice", "taskset": "/usr/bin/taskset"}.get) \
        == ["/usr/bin/setpriv", "--pdeathsig", "TERM"]
    assert "no supported devices" in adsb.GONE_WORDS
    assert adsb.stopped_state("no supported devices found.", True) == adsb.NO_DONGLE


@pytest.mark.parametrize("device", ["--device <index|serial>", "--device=<index|serial>", "--device-index <index>"])
def test_current_and_legacy_device_options_are_detected_and_used(monkeypatch, device):
    binary = "/usr/local/bin/dump1090-fa"
    text = device + "\n--raw  Show only messages hex values\n--fix\n"
    assert adsbfit.find_dump1090({"dump1090-fa": binary}.get, runner_for({binary: text})) == binary
    monkeypatch.setattr(adsbfit, "_line_buffered", lambda: [])
    argv = adsbfit.dump1090_command(binary)
    assert argv[:4] == [binary, "--device-index" if "--device-index" in device else "--device", "0", "--raw"]


@pytest.mark.parametrize("text", ["--device-type rtlsdr\n--raw", "--device 0\n--raw-out", "--device-indexed\n--raw"])
def test_similar_option_names_do_not_qualify_as_a_supported_decoder(text):
    binary = "/usr/bin/dump1090"
    assert adsbfit.find_dump1090({"dump1090": binary}.get, runner_for({binary: text})) == ""


def test_readsb_fallback_selects_rtlsdr_before_the_device_and_uses_auto_gain(monkeypatch):
    binary = "/usr/bin/readsb"
    text = "--device-type=<type>\n--device=<index|serial>\n--raw\n--gain=<db>\n--ppm=<ppm>\n"
    monkeypatch.setattr(adsbfit, "_line_buffered", lambda: [])
    monkeypatch.setattr(subprocess, "run", runner_for({binary: text}))
    assert adsbfit.find_rtl_adsb({"readsb": binary}.get) == binary
    sdrset.load({"adsb_gain": "auto", "sdr_ppm": 12})
    assert adsb.rtl_command(binary) == [binary, "--device-type", "rtlsdr", "--device", "0", "--raw",
                                      "--gain", "auto", "--ppm", "12"]
    assert adsbfit.program_words({"readsb": binary}.get) == "readsb"


def test_the_aircraft_tab_says_what_listens_and_how_much_it_hears():
    from qmdesk.skypage import Pulse, empty_map_words, listen_words
    on = {"listening": True, "raw": True, "detail": "Listening"}
    pulse, sky = Pulse(), object()
    pulse.add(sky, 0, 10.0)
    assert pulse.rate() is None
    pulse.add(sky, 46, 12.0)
    assert pulse.rate() == pytest.approx(23.0)
    assert listen_words(on, "dump1090-mutability", 23.0) == \
        "Listening with dump1090-mutability  ·  23 messages a second"
    assert listen_words(on, "rtl_adsb", 0.4).endswith("0.4 messages a second")
    assert listen_words(dict(on, shared=True), "rtl_adsb", None) == "Listening"
    assert "dump1090" in empty_map_words(on, True, 0, 0, 0, None, "rtl_adsb")
    assert "dump1090" not in empty_map_words(on, True, 0, 0, 0, None, "dump1090-mutability")


def samples(frames):
    """Frames as an RTL-SDR stick gives them: 8 bit I/Q at 2.4 MHz, with noise."""
    rnd = random.Random(3)
    chips = bytearray()
    for data in frames:
        bits = "".join(format(b, "08b") for b in data)
        for c in "1010000101000000":
            chips += bytes([c == "1"]) * 12
        for b in bits:
            chips += bytes([b == "1"]) * 12 + bytes([b == "0"]) * 12
        chips += bytes(24 * 1500)
    out = bytearray()
    for i in range(0, len(chips) - 10, 10):
        m = sum(chips[i:i + 10]) * 7.0
        ph = rnd.random() * 2 * math.pi
        out += bytes((max(0, min(255, int(127.5 + m * math.cos(ph) + rnd.gauss(0, 2)))),
                      max(0, min(255, int(127.5 + m * math.sin(ph) + rnd.gauss(0, 2))))))
    return bytes(out)


@pytest.mark.skipif(not shutil.which("dump1090-mutability"), reason="dump1090-mutability is not installed")
def test_a_real_dump1090_prints_what_the_engine_reads(tmp_path):
    iq = tmp_path / "sky.bin"
    iq.write_bytes(samples([KLM, EVEN, ODD, flip(KLM, 50)] * 3))
    found = adsbfit.find_dump1090()
    argv = [a for a in adsb.rtl_command(found) if a not in ("--device-index", "0")]
    done = subprocess.run(argv + ["--ifile", str(iq)], capture_output=True, timeout=30)
    lines = done.stdout.splitlines()
    d = modes.Decoder()
    took = [d.line(line, float(i)) for i, line in enumerate(lines)]
    assert len(lines) >= 12 and all(took)
    assert lines.count(b"*8d4840d6202cc371c32ce0576098;") >= 4                # the damaged one, mended by --fix
    assert d.planes[0x4840D6].flight.strip() == "KLM1023" and d.planes[0x40621D].placed
