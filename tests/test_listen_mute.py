"""Mute affects the speaker samples, preserving recording and receiver state."""

import io
import wave
from types import SimpleNamespace

import pytest

from qmdesk import listen


@pytest.mark.parametrize("mode", list(listen.MODES))
def test_mute_keeps_original_pcm_in_recording_and_preserves_volume(tmp_path, mode):
    pcm = b"\x01\x00\xfe\xff" * 128
    listener = listen.Listener(0, ["162550000"], mode=mode, volume=70)
    speaker = io.BytesIO()
    listener._radio = SimpleNamespace(stdout=io.BytesIO(pcm))
    listener._player = SimpleNamespace(stdin=speaker)
    path = listener.record(tmp_path)
    listener.set_muted(True)
    listener._pump()
    listener.stop_recording()
    assert speaker.getvalue() == bytes(len(pcm))
    with wave.open(str(path), "rb") as recording:
        assert recording.readframes(256) == pcm
        assert recording.getframerate() == listen.rate_of(mode)
    assert listener.volume == 70 and listener.bytes == len(pcm)
    assert listener.status()["muted"]
    listener.set_muted(False)
    listener._radio.stdout = io.BytesIO(pcm)
    listener._pump()
    assert any(speaker.getvalue()[len(pcm):])
    assert listener.volume == 70 and not listener.status()["muted"]
