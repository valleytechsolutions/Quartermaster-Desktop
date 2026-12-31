"""Radio plays reception, not static: shortwave sticks, a V4's own driver, and settings the receiver refused."""

import io
from types import SimpleNamespace
import time

import pytest

from qmdesk import hwpages, listen, sdrtools


class Proc:
    def __init__(self, errors=b"", seconds=5.0):
        self.over, self.end = False, time.monotonic() + seconds
        self.stderr, self.stdin, self.stdout = io.BytesIO(errors), io.BytesIO(), self

    def read(self, n=-1):
        time.sleep(0.01)
        return b"" if self.over or time.monotonic() > self.end else b"\x00\x20" * 1000

    read1 = read

    def fileno(self):
        raise OSError

    def close(self):
        pass

    def poll(self):
        return 0 if self.over else None

    def terminate(self):
        self.over = True

    kill = terminate

    def wait(self, timeout=None):
        return 0


def listener(errors=b"", freqs=("121500000",), **kwargs):
    made = []

    def launch(args, **_):
        made.append((args, Proc(errors if len(made) == 0 else b"")))
        return made[-1][1]
    return listen.Listener(0, list(freqs), "am", launcher=launch, which=lambda name: name, **kwargs), made


def until(condition, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        time.sleep(0.01)
    return condition()


@pytest.mark.parametrize("label,model", [
    ("RTLSDRBlog Blog V4", "v4"), ("RTLSDRBlog Blog V4L", "v4l"), ("RTL-SDR Blog V4 Lite", "v4l"),
    ("RTLSDRBlog Blog V3", "v3"), ("NESDR Nano 2", ""), ("Generic RTL2832U V4", ""), (None, "")])
def test_blog_sticks_are_told_apart_by_their_own_name(label, model):
    assert listen.model_of(label) == model


def test_shortwave_is_its_own_scan():
    assert listen.below_hf(["7200000"]) and not listen.below_hf(["121500000"])
    with pytest.raises(ValueError):
        listen.below_hf(["7200000", "121500000"])


@pytest.mark.parametrize("line,why", [(b"WARNING: Failed to set center freq.\n", listen.NO_TUNE),
                                      (b"WARNING: Failed to set sample rate.\n", listen.NO_RATE)])
def test_a_refused_setting_ends_radio_with_words(line, why):
    radio, made = listener(line)
    assert radio.start()
    assert until(lambda: radio.state == "failed") and radio.error == why
    assert until(lambda: all(proc.over for _args, proc in made))
    radio.stop()


def test_a_scan_goes_on_past_a_channel_it_could_not_tune():
    radio, _ = listener(b"WARNING: Failed to set center freq.\n", ("121500000", "122800000"))
    assert radio.start() and until(lambda: radio.bytes > 0)
    assert radio.state == "running"
    radio.stop()


def test_a_v4_plays_once_its_driver_names_itself():
    radio, _ = listener(b"RTL-SDR Blog V4 Detected\n", model="v4")
    assert radio.start() and until(lambda: radio.bytes > 0)
    assert radio.state == "running" and not radio.status()["checking"]
    radio.stop()


def test_a_v4_on_the_wrong_driver_is_not_played(monkeypatch):
    monkeypatch.setattr(listen, "DRIVER_WAIT", 0.1)
    radio, _ = listener(b"Found Rafael Micro R828D tuner\n", model="v4")
    assert radio.start() and radio.status()["checking"]
    assert until(lambda: radio.state == "failed") and radio.error == listen.DRIVER_NOT_SEEN["v4"]
    assert radio.bytes == 0
    radio.stop()


def test_a_v3_samples_directly_only_below_24_mhz_and_only_with_a_capable_rtl_fm(monkeypatch):
    monkeypatch.setattr(listen, "has_direct2", lambda *a: True)
    low, made = listener(freqs=("7200000",), model="v3")
    assert low.start() and made[0][0][made[0][0].index("-E"):][:2] == ["-E", "direct2"]
    low.stop()
    high, made = listener(model="v3")
    assert high.start() and "direct2" not in made[0][0]
    high.stop()
    monkeypatch.setattr(listen, "has_direct2", lambda *a: False)
    old, made = listener(freqs=("7200000",), model="v3")
    assert not old.start() and old.error == listen.NO_DIRECT and not made


def controller(labels):
    return SimpleNamespace(sensor_dongles=lambda: [{"label": text} for text in labels])


def test_shortwave_takes_the_stick_that_hears_it(monkeypatch):
    monkeypatch.setattr(sdrtools, "stick_count", lambda ctl: len(ctl.sensor_dongles()))
    monkeypatch.setattr(sdrtools, "holders", lambda ctl, count=None: [])
    ctl = controller(["RTLSDRBlog Blog V4", "NESDR Nano 2"])
    assert sdrtools.stick_for(ctl, ["121500000"]) == (None, "")
    assert sdrtools.stick_for(ctl, ["7200000"]) == (0, "")
    assert sdrtools.stick_for(controller(["NESDR Nano 2"]), ["7200000"]) == (None, listen.NO_HF)
    assert sdrtools.stick_for(controller([]), ["7200000"])[1] == sdrtools.NO_STICK


def test_six_ghz_blames_the_country_only_when_it_is_unset():
    off = {"six_off": True, "six_ghz": "disabled", "label": "MT7921AU tri-band"}
    assert hwpages.six_ghz_note(off, False)[1] == hwpages.SIX_OFF
    assert hwpages.six_ghz_note(off, True)[1] == hwpages.SIX_BLOCKED
    quiet = {"six_ghz": "unreported", "label": "MT7921AU tri-band"}
    assert hwpages.six_ghz_note(quiet, True) == ("6 GHz not reported", hwpages.SIX_UNREPORTED)
    assert hwpages.six_ghz_note(dict(quiet, label="MT7612U dual-band"), True) is None
    assert hwpages.six_ghz_note({"six_ghz": "enabled", "label": "tri-band"}, True) is None


def test_the_receiver_choice_shows_only_with_a_hackrf(tmp_path, monkeypatch):
    from tests.test_listen_touch import window_with
    from PySide6.QtWidgets import QApplication
    from qmdesk import hackrf_listen
    serial = "0123456789abcdef0123456789abcdef"
    w = window_with(tmp_path, QApplication.instance() or QApplication([]))
    try:
        page = w.pages["Listen"]
        w.open_page("Listen")
        assert not page.receiver.isVisible() and page.squelch.isEnabled()
        monkeypatch.setattr(w.ctl, "demo", False)
        monkeypatch.setattr(hackrf_listen.hackrf_aircraft, "LINUX", True)
        monkeypatch.setattr(hackrf_listen.hackrf, "devices", lambda *a: [{"serial": serial, "label": "HackRF One"}])
        page._show_receivers()
        assert page.receiver.isVisible() and page.receiver.count() == 2
        page.receiver.setCurrentIndex(1)
        page._receiver_picked()
        assert w.ctl.prefs["listen_receiver"] == hackrf_listen.CHOICE + serial and not page.squelch.isEnabled()
        monkeypatch.setattr(hackrf_listen.hackrf, "devices", lambda *a: [])
        page._show_receivers()
        assert "not connected" in page.receiver.currentText()
        assert w.ctl.start_listen(["121500000"], "am", 0, "auto", 70) == hackrf_listen.GONE
        page.receiver.setCurrentIndex(0)
        page._receiver_picked()
        assert not page.receiver.isVisible() and page.squelch.isEnabled()
    finally:
        w.ctl.demo = True
        w.close()
