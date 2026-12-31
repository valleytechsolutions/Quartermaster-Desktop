"""What Radio and the Waterfall recorded, and the Recordings tab: files made here, and a player that only counts."""

import json
import os
import struct
import threading
import time
import wave

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import listen, prefs, receiver, recordings, sdrset, theme
from qmdesk.core import Controller

WHERE = {"valid": True, "latitude": 38.9012345678, "longitude": -77.0365}


def sound(path, seconds=2.0, rate=8000, channels=1, loud=None):
    """A tone, as loud as `loud(t)` says."""
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(seconds * rate)) / rate
    tone = np.sin(2 * np.pi * 440 * t) * (0.5 if loud is None else loud(t))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.repeat(tone, channels) * 32767).astype("<i2").tobytes())
    return path


def iq(path, seconds=1.0, rate=1_024_000, offset=250_000):
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(seconds * rate)) / rate
    wave_ = 0.5 * np.exp(2j * np.pi * offset * t) + np.random.default_rng(1).normal(0, 0.01, len(t))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.stack((wave_.real, wave_.imag), 1) * 32000).astype("<i2").tobytes())
    return path


def until(check, seconds=8.0, app=None):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    return bool(check())


# The folder

def test_names_say_the_frequency_the_mode_and_the_time(tmp_path):
    stamp = time.mktime((2026, 12, 31, 15, 41, 47, 0, 0, -1))
    ours = receiver.sound_name(tmp_path, 162_550_000, "fm", stamp).name
    assert recordings.in_name(ours) == (162_550_000, "fm") and recordings.began(ours, 0) == stamp
    scan = listen.recording_name(tmp_path, ["118000000:137000000:25000"], "am", stamp).name
    assert recordings.in_name(scan) == (118_000_000, "am")
    air = receiver.iq_name(tmp_path, 100_800_000, stamp).name
    assert recordings.in_name(air) == (100_800_000, "") and recordings.began(air, 0) == stamp
    assert recordings.in_name("audio_101100000Hz_12-30-00_01-01-2026.wav")[0] == 101_100_000        # SDR++
    assert recordings.in_name("holiday.wav") == (0, "") and recordings.began("holiday.wav", 7.0) == 7.0


def test_the_folder_is_listed_with_what_is_known(tmp_path):
    library = recordings.Library(tmp_path / "listen", lambda: WHERE)
    assert library.rows() == [] and not (tmp_path / "listen").exists()      # looking makes nothing
    folder = tmp_path / "listen"
    a = sound(folder / "listen_20261231-154147_162.550MHz_fm.wav", 3)
    b = iq(folder / "baseband_100800000Hz_20261231-160000.wav")
    being = sound(folder / "listen_20261231-170000_121.500MHz_am.wav")
    (folder / "notes.txt").write_text("x")
    (folder / "broken.wav").write_bytes(b"nothing here")
    library.begun(a, 162_550_123, "fm", station="WXK")
    rows = library.rows([str(being)])
    assert [r["name"] for r in rows] == [b.name, a.name]                    # newest first, by their own names
    assert (rows[0]["kind"], rows[0]["hz"], rows[0]["seconds"]) == ("iq", 100_800_000, 1.0)
    assert (rows[1]["kind"], rows[1]["hz"], rows[1]["station"], rows[1]["seconds"]) == ("sound", 162_550_123, "WXK", 3.0)
    assert (rows[1]["lat"], rows[1]["lon"]) == (38.901235, -77.0365)
    assert len(library.rows()) == 3


def test_what_is_written_down_is_kept_and_goes_with_the_file(tmp_path):
    a, b = sound(tmp_path / "a_100.000MHz_fm.wav"), sound(tmp_path / "b_101.000MHz_fm.wav")
    library = recordings.Library(tmp_path)
    assert library.note(a.name, title="Tower", text="busy", star=True)
    library.begun(b, 101_000_000, "fm")
    row = next(r for r in recordings.Library(tmp_path).rows() if r["name"] == a.name)
    assert (row["title"], row["text"], row["star"]) == ("Tower", "busy", True)
    library.note(a.name, title="", star=False)
    assert json.loads((tmp_path / recordings.NOTES).read_text())["recordings"][a.name] == {"text": "busy"}
    a.unlink()
    b.unlink()
    library.rows()          # what the person wrote is kept in case the file comes back, the rest is not
    assert set(json.loads((tmp_path / recordings.NOTES).read_text())["recordings"]) == {a.name}
    sound(a)
    library.delete(a.name)
    assert not a.exists() and not json.loads((tmp_path / recordings.NOTES).read_text())["recordings"]
    library.delete(a.name)                              # twice is no error
    (tmp_path / recordings.NOTES).write_text("{oops")
    sound(b)
    assert len(recordings.Library(tmp_path).rows()) == 1
    assert (tmp_path / "recordings.broken.json").read_text() == "{oops"


def test_deleting_waits_for_a_file_that_is_open_a_moment_longer(tmp_path, monkeypatch):
    path, real, tries = sound(tmp_path / "a.wav"), type(tmp_path).unlink, []

    def unlink(self, missing_ok=False):
        tries.append(self)
        if len(tries) < 4:
            raise PermissionError(13, "in use")
        real(self, missing_ok=missing_ok)
    monkeypatch.setattr(type(tmp_path), "unlink", unlink)
    recordings.Library(tmp_path).delete("a.wav")
    assert len(tries) == 4 and not path.exists()
    sound(path)
    monkeypatch.setattr(type(tmp_path), "unlink", lambda self, missing_ok=False: tries.clear() or unlink(self))
    with pytest.raises(PermissionError):
        recordings.Library(tmp_path).delete("a.wav")


def test_a_name_cannot_reach_outside_the_folder(tmp_path):
    outside = sound(tmp_path / "keep.wav")
    recordings.Library(tmp_path / "listen").delete("../keep.wav")
    assert outside.exists()


def test_a_recording_cut_off_by_a_crash_is_put_right(tmp_path):
    path = sound(tmp_path / "listen_20261231-154147_162.550MHz_fm.wav", 2)
    raw = bytearray(path.read_bytes())
    raw[4:8], raw[40:44] = struct.pack("<I", 36), struct.pack("<I", 0)
    path.write_bytes(raw + b"\1")
    library = recordings.Library(tmp_path)
    assert library.rows() == [] and path.read_bytes() == raw + b"\1"        # it may still be being written
    os.utime(path, (time.time() - 100,) * 2)
    assert library.rows()[0]["seconds"] == 2.0
    before = path.read_bytes()
    assert not recordings.repair(path) and path.read_bytes() == before


def test_what_a_frequency_is_called():
    marks = [{"hz": 162_550_000, "name": "Weather 1"}, {"hz": 101_100_000, "name": "Big FM"}]
    assert recordings.called(162_551_000, "fm", marks) == "Weather 1"
    assert recordings.called(101_130_000, "wbfm", marks) == "Big FM" and recordings.called(101_130_000, "fm", marks) == "FM radio"
    assert recordings.called(0) == recordings.called(5_000_000) == ""


def test_a_picture_nobody_waits_for_is_given_up(tmp_path):
    path = sound(tmp_path / "a.wav")
    assert recordings.loudness(path, stopped=lambda: True) is None
    assert recordings.waterfall(iq(tmp_path / "b.wav"), stopped=lambda: True) is None


def test_pictures(tmp_path):
    levels = recordings.loudness(sound(tmp_path / "a.wav", 4, loud=lambda t: np.where(t < 2, 0.0, 0.6)), 100)
    assert len(levels) == 100 and levels[:49].max() < 0.01 and 0.55 < levels[51:].min() <= levels.max() < 0.65
    power = recordings.waterfall(iq(tmp_path / "b.wav"), 50, 96)
    assert power.shape == (96, 50)
    # 250 kHz over the middle of a picture 1.024 MHz high, with the highest frequency on top.
    assert set(np.argmax(power, axis=0)) <= {23, 24, 25} and -9 < power.max() < -3 and np.median(power) < -50


# Playing

class Sink:
    """A sound player that keeps what it gets."""

    def __init__(self, rate, channels):
        self.rate, self.channels, self.data, self.ended = rate, channels, [], threading.Event()
        self.stdin = self

    def write(self, data):
        if self.ended.is_set():
            raise ValueError("closed")
        self.data.append(data)

    def flush(self):
        pass

    close = flush

    def terminate(self):
        self.ended.set()

    def wait(self, timeout=None):
        return 0

    @property
    def seconds(self):
        return sum(map(len, self.data)) / (2.0 * self.rate * self.channels)


def play(path, **more):
    made = []
    out = recordings.Playback(path, opener=lambda *a: made.append(Sink(*a)) or made[0], **more)
    return out, made[0]


def test_it_plays_to_the_end_in_its_own_time(tmp_path):
    path = sound(tmp_path / "a.wav", 1.0, 48000, 2)
    began = time.monotonic()
    out, sink = play(path)
    assert (sink.rate, sink.channels) == (48000, 2)
    time.sleep(0.3)
    assert 0.1 < out.position() < 0.6 and sink.seconds < 0.95
    assert until(lambda: out.state == "finished") and 0.9 < time.monotonic() - began < 3
    assert b"".join(sink.data) == wave.open(str(path)).readframes(48000) and sink.ended.is_set()
    assert out.position() == pytest.approx(1.0) and not out.running


def test_pause_seek_and_stop(tmp_path):
    out, sink = play(sound(tmp_path / "a.wav", 60.0), start=10.0)
    assert until(lambda: 10.1 < out.position() < 12)
    out.pause()
    at, had = out.position(), len(sink.data)
    time.sleep(0.2)
    assert out.position() == at and len(sink.data) <= had + 1 and out.state == "paused" and out.running
    out.seek(30)
    assert out.position() == 30 and out.state == "paused"
    out.resume()
    assert until(lambda: out.position() > 30.1) and out.position() < 32
    out.seek(1000)                              # past the end: the very end
    assert until(lambda: out.state == "finished")
    out, sink = play(tmp_path / "a.wav")
    out.stop()
    assert out.state == "stopped" and not out.thread.is_alive() and sink.ended.is_set()


def test_silence_is_passed_over(tmp_path):
    path = sound(tmp_path / "a.wav", 20.0, loud=lambda t: np.where((t < 0.5) | (t > 19.5), 0.5, 0.0))
    began = time.monotonic()
    out, sink = play(path, skip_quiet=True)
    assert until(lambda: out.state == "finished") and time.monotonic() - began < 5
    assert 1.4 < sink.seconds < 1.8                 # both ends, and the moment that showed it was silence


def test_volume_and_what_cannot_be_played(tmp_path):
    out, sink = play(sound(tmp_path / "a.wav", 0.3), volume=0)
    assert until(lambda: out.state == "finished") and not any(b"".join(sink.data))
    with wave.open(str(tmp_path / "b.wav"), "wb") as f:
        f.setparams((1, 1, 8000, 0, "NONE", ""))
        f.writeframes(b"\x80" * 8000)
    with pytest.raises(ValueError, match="16-bit"):
        play(tmp_path / "b.wav")

    def none(*_args):
        raise OSError("no speaker")
    with pytest.raises(OSError):
        recordings.Playback(tmp_path / "a.wav", opener=none)
    out, sink = play(sound(tmp_path / "c.wav", 5))
    sink.ended.set()                                # the player went away
    assert until(lambda: out.state == "failed") and out.error


def test_a_player_program_starts_with_little_sound_in_hand(monkeypatch):
    monkeypatch.setattr(listen, "WINDOWS", False)
    made = []
    for name in ("paplay", "aplay", "pw-cat"):
        for quick in (False, True):
            listen.open_player(48000, 2, {name: "/usr/bin/" + name}.get, lambda args, **_k: made.append(args), quick)
    assert [args[-1] for args in made[1::2]] == ["--latency-msec=200", "--buffer-time=200000", "-"]
    assert all(args[:len(plain)] == plain for plain, args in zip(made[::2], made[1::2]))


# The tab

@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctl(tmp_path):
    controller = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    yield controller
    controller.close()
    sdrset.load({})


@pytest.fixture
def window(app, ctl):
    from qmdesk.window import MainWindow
    folder = ctl.root / "listen"
    sound(folder / "listen_20261230-100000_162.550MHz_fm.wav", 30)
    sound(folder / "listen_20261231-154147_121.500MHz_am.wav", 5)
    iq(folder / "baseband_100800000Hz_20261231-160000.wav", 2)
    w = MainWindow(ctl)
    w.resize(1100, 700)
    w.show()
    w.open_page("Recordings")
    assert until(lambda: w.pages["Recordings"].list.count() == 3, app=app)
    yield w
    w.close()


def pick(page, start):
    for i in range(page.list.count()):
        if page.list.item(i).data(Qt.ItemDataRole.UserRole).startswith(start):
            page.list.setCurrentRow(i)
            return
    raise AssertionError(start)


def test_the_tab_lists_finds_and_sorts(window, app):
    page = window.pages["Recordings"]
    first = lambda: page.list.item(0).text()
    assert first().startswith("100.800 MHz") and "IQ" in first() and page.row["kind"] == "iq"
    assert page.b_play.text() == "Open in Waterfall" and page.volume.isHidden()
    assert until(lambda: page.picture.image is not None, app=app)
    page.order_box.setCurrentText("Longest first")
    assert first().startswith("162.550 MHz  ·  Weather 1") and "0:30" in first()
    page.order_box.setCurrentText("By frequency")
    assert first().startswith("100.800")
    page.show_box.setCurrentText("Sound")
    assert page.list.count() == 2 and first().startswith("121.500 MHz  ·  Air emergency")
    page.search.setText("weather")
    assert page.list.count() == 1 and page.total.text().startswith("1 recording  ·  0:30")
    page.search.setText("nothing like it")
    assert page.list.count() == 0 and page.hint.text() == "Nothing matches." and not page.b_play.isEnabled()


def test_names_notes_and_stars(window, app, ctl):
    page = window.pages["Recordings"]
    pick(page, "listen_20261231")
    page.edit_name.setText("Mayday")
    page.edit_name.editingFinished.emit()
    page.edit_note.setText("ends at 0:04")
    page.edit_note.editingFinished.emit()
    page.toggle_star()
    assert page.name.text() == "Mayday" and page.about.text().startswith("121.500 MHz")
    page.show_box.setCurrentText("Starred")
    assert page.list.count() == 1 and page.list.item(0).text().startswith("★ Mayday")
    page.search.setText("0:04")
    assert page.list.count() == 1
    assert recordings.Library(ctl.root / "listen").rows()[1]["title"] == "Mayday"


def test_playing_from_the_tab(window, app):
    page = window.pages["Recordings"]
    pick(page, "listen_20261230")
    assert until(lambda: page.picture.levels is not None, app=app)
    page.play()
    hub = window.pages["RTL-SDR"]
    window.refresh()
    assert page.b_play.text() == "Pause" and hub.buttons["Recordings"].running
    spot = QPointF(page.picture.width() * 0.5, 20).toPoint()
    QTest.mouseClick(page.picture, Qt.MouseButton.LeftButton, pos=spot)
    assert until(lambda: 15 < page.player.position() < 17, app=app)
    page.skip(-10)
    assert until(lambda: 5 < page.player.position() < 8, app=app)
    window.activateWindow()
    page.list.setFocus()
    assert until(page.list.hasFocus, app=app)
    QTest.keyClick(page.list, Qt.Key.Key_Space)
    assert page.player.state == "paused" and page.b_play.text() == "Play"
    page.play()
    page.skip(100)
    assert until(lambda: page.player is None, app=app) and page.b_play.text() == "Play"
    page.play()
    old = page.player
    pick(page, "listen_20261231")                           # another one: the first stops
    assert old.state == "stopped" and page.player is None


def test_an_iq_recording_opens_in_the_waterfall_and_a_frequency_tunes(window, app, ctl):
    page, live = window.pages["Recordings"], window.pages["Waterfall"]
    pick(page, "baseband")
    page.play()
    assert until(lambda: ctl.receiving() and ctl.receiver.source.fixed, app=app)
    assert window.pages["RTL-SDR"].current == "Waterfall" and live.playing.endswith("160000.wav")
    window.open_page("Recordings")
    pick(page, "listen_20261230")
    page.tune()
    assert until(lambda: ctl.receiving() and not ctl.receiver.source.fixed, app=app)
    assert (live.hz, live.mode) == (162_550_000, "fm") and not live.playing


def test_deleting_asks_once_and_moves_on(window, app, ctl):
    page = window.pages["Recordings"]
    page.list.setCurrentRow(1)
    page.play()
    page.b_delete.click()
    assert page.list.count() == 3 and page.b_delete.text() == "Delete it?"
    page.list.setCurrentRow(2)
    assert page.b_delete.text() == "Delete"                 # asked about another one
    page.list.setCurrentRow(1)
    page.b_delete.click()
    page.b_delete.click()
    assert page.list.count() == 2 and page.list.currentRow() == 1
    assert len(list((ctl.root / "listen").glob("*.wav"))) == 2
    assert until(lambda: not page.reader.busy, app=app) and page.list.count() == 2


def test_a_recording_shows_while_it_is_made_and_after(window, app, ctl):
    page, live = window.pages["Recordings"], window.pages["Waterfall"]
    live.tune(100_300_000, "wbfm")
    live.toggle_sound()                                     # starts the receiver by itself
    assert until(lambda: ctl.receiver.state == "running" and ctl.receiver.power > -60, app=app)
    window.refresh()
    assert live.b_record.text() == "Stop recording"
    time.sleep(0.8)
    window.open_page("Recordings")
    assert page.now.isVisible() and "100.300 MHz" in page.now_words.text() and page.list.count() == 3
    page.b_end.click()
    assert until(lambda: page.list.count() == 4, app=app) and not page.now.isVisible()
    assert page.list.item(0).text().startswith("100.300 MHz") and page.rows[0]["mode"] == "wbfm"
    assert "at " in (pick(page, page.rows[0]["name"]) or page.about.text())          # the demo knows where it is


def test_radio_records_from_a_standstill(window, app, ctl):
    radio = window.pages["Radio"]
    window.open_page("Radio")
    radio.pick("air_guard")
    radio.toggle_record()
    assert ctl.listening() and ctl.listener.recording
    assert until(lambda: ctl.listener.bytes > 20_000, app=app)
    radio.toggle_record()
    window.open_page("Recordings")
    page = window.pages["Recordings"]
    assert until(lambda: page.list.count() == 4, app=app) and page.rows[0]["hz"] == 121_500_000


@pytest.mark.linux_fonts
def test_the_tab_fits_every_shape_with_something_in_it(window, app):
    from tests.test_rotation import SIZES, overflow
    app.setStyleSheet(theme.STYLE)
    try:
        page = window.pages["Recordings"]
        window.pages["Waterfall"].toggle_sound()
        for size in SIZES:
            window.resize(*size)
            for start in ("baseband", "listen_20261230"):
                pick(page, start)
                window.open_page("Recordings")
                window.refresh()
                for _ in range(4):
                    app.processEvents()
                hub = window.pages["RTL-SDR"]
                assert hub.minimumSizeHint().width() <= hub.width(), (size, start)
                assert not overflow(hub), (size, start, overflow(hub)[:5])
    finally:
        app.setStyleSheet("")


def test_the_settings_have_defaults():
    assert {"rec_show", "rec_order", "rec_volume", "rec_skip_quiet", "rx_split"} <= set(prefs.DEFAULTS)
