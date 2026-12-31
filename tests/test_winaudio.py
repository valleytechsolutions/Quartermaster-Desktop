"""Radio sound on Windows comes from the app itself, without a player program and its console window. The Windows
sound system is played by a stand-in here, except in the one test that only runs on Windows."""

import ctypes
import subprocess
import sys
import threading
import time

import pytest

from qmdesk import dsp, listen, receiver, winaudio


class Speakers:
    """winmm with a clock of its own: sound is played only while the test lets time pass."""

    def __init__(self, error=0):
        self.error, self.now = error, 0.0
        self.calls, self.lined, self.heard = [], [], b""
        self.paused = self.stuck = False
        self.opened = self.closed = 0
        self.left = 0.0
        self.rate = None

    def waveOutOpen(self, handle, device, fmt, callback, instance, flags):
        if self.error:
            return self.error
        self.opened += 1
        self.stuck, self.left = False, 0.0
        self.rate = fmt._obj.bytes_per_second
        self.format = (fmt._obj.tag, fmt._obj.channels, fmt._obj.rate, fmt._obj.align, fmt._obj.bits)
        handle._obj.value = self.opened
        return 0

    def waveOutPrepareHeader(self, handle, header, size):
        header._obj.flags |= winaudio.PREPARED
        return 0

    def waveOutWrite(self, handle, header, size):
        if self.stuck:
            return 6
        self.lined.append(header._obj)
        return 0

    def waveOutUnprepareHeader(self, handle, header, size):
        assert header._obj not in self.lined, "a block was taken back while it was still being played"
        header._obj.flags &= ~winaudio.PREPARED
        return 0

    def waveOutPause(self, handle):
        self.paused = True
        return 0

    def waveOutRestart(self, handle):
        self.paused = False
        return 0

    def waveOutReset(self, handle):
        for header in self.lined:
            header.flags |= winaudio.DONE
        self.lined = []
        return 0

    def waveOutClose(self, handle):
        self.closed += 1
        return 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.paused or self.stuck:
            return
        self.left += seconds
        while self.lined and self.lined[0].length / self.rate <= self.left + 1e-9:
            header = self.lined.pop(0)
            self.left -= header.length / self.rate
            self.heard += ctypes.string_at(header.data, header.length)
            header.flags |= winaudio.DONE
        if not self.lined:
            self.left = 0.0


def player(speakers, rate=24000, channels=1):
    return winaudio.Player(rate, channels, library=speakers, sleep=speakers.sleep, clock=speakers.clock)


def test_everything_written_is_played_in_order_and_a_write_waits_its_turn():
    speakers = Speakers()
    out = player(speakers, 48000, 2)
    assert speakers.format == (1, 2, 48000, 4, 16)
    sound = bytes(range(256)) * 1500                            # two seconds
    for start in range(0, len(sound), 4000):
        out.stdin.write(sound[start:start + 4000])
        out.stdin.flush()
        assert sum(h.length for h in speakers.lined) / speakers.rate < winaudio.QUEUE_SECONDS + winaudio.BLOCK_SECONDS
    assert speakers.now > 1.5                                   # as fast as it is heard, not faster
    speakers.sleep(1.0)
    assert speakers.heard == sound
    out.terminate()
    assert speakers.closed == 1 and out.wait(1.0) == 0 and out.poll() == 0


def test_it_gathers_a_little_before_it_starts_and_after_it_ran_dry():
    speakers = Speakers()
    out = player(speakers)
    block = b"\x01\x00" * 480                                   # 20 ms
    out.write(block)
    assert speakers.paused
    for _ in range(3):
        out.write(block)
    assert not speakers.paused
    speakers.sleep(0.5)                                         # nothing came for a while: the squelch closed
    out.write(block)
    assert speakers.paused and speakers.heard == block * 4
    out.write(block * 4)
    assert not speakers.paused


def test_it_ends_at_once_and_twice_and_takes_nothing_afterwards():
    speakers = Speakers()
    out = player(speakers)
    out.write(b"\0" * 9600)
    with pytest.raises(subprocess.TimeoutExpired):
        out.wait(0)
    out.close()
    out.terminate()
    assert speakers.closed == 1 and not speakers.lined
    with pytest.raises(ValueError):
        out.write(b"\0\0")


def test_no_speaker_is_said_in_words():
    with pytest.raises(OSError, match="no speaker or headphones"):
        player(Speakers(error=2))


def test_headphones_pulled_out_go_on_with_the_next_output():
    speakers = Speakers()
    out = player(speakers)
    out.write(b"\1\0" * 4800)
    speakers.stuck = True
    out.write(b"\2\0" * 4800)
    assert speakers.opened == 2 and speakers.closed == 1
    speakers.sleep(0.3)
    assert speakers.heard.endswith(b"\2\0" * 4800)
    speakers.stuck, speakers.error = True, 2                    # and none left
    with pytest.raises(OSError):
        out.write(b"\3\0" * 4800)


def test_an_output_that_stops_playing_is_opened_again():
    speakers = Speakers()
    out = player(speakers)
    out.write(b"\1\0" * 4800)
    speakers.waveOutRestart = lambda handle: 0
    speakers.paused = True                                      # accepts sound, plays none of it
    out.write(b"\1\0" * 9600)
    assert speakers.opened == 2 and speakers.now >= winaudio.STUCK_SECONDS


def test_windows_starts_no_player_program(monkeypatch):
    """A player program brings a console window along: none is started, whether or not ffplay is there."""
    made = []

    class Sound:
        def __init__(self, rate, channels):
            made.append((rate, channels))
            self.stdin, self.data, self.got = self, b"", threading.Event()

        def write(self, data):
            self.data += data
            self.got.set()

        def flush(self): pass
        def close(self): pass
        def terminate(self): self.ended = True
        def wait(self, timeout=None): return 0

    def launcher(*args, **kwargs):
        raise AssertionError("a program was started: %r" % (args,))
    monkeypatch.setattr(listen, "WINDOWS", True)
    monkeypatch.setattr(winaudio, "Player", Sound)
    speaker = receiver.Speaker(launcher)
    speaker.play(b"\1\0\1\0")
    assert speaker.process.got.wait(3) and not speaker.error
    speaker.close()
    assert speaker.process.ended and speaker.process.data == b"\1\0\1\0"
    listen.open_player(24000, launcher=launcher)
    assert made == [(dsp.AUDIO_RATE, 2), (24000, 1)]
    assert listen.lacks(lambda name: name if name == "rtl_fm" else None) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="the sound system of Windows itself")
def test_the_sound_system_of_windows_takes_it():
    try:
        out = winaudio.Player(48000, 2)
    except OSError as exc:
        pytest.skip(str(exc))                                   # a build machine without an output
    began = time.monotonic()
    out.write(bytes(48000 * 4))                                 # one second of silence
    assert 0.4 < time.monotonic() - began < 5
    out.terminate()
    assert out.poll() == 0
