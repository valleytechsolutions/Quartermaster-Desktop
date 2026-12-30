"""Audio preparation and playback lifetimes, without speakers or external decoders."""

import io
import json
import os
import subprocess
import sys
import threading
from types import SimpleNamespace
import wave

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, drive_watch, tones
from qmdesk import deskwatch, settingspage


WindowsPlayback = tones.WindowsPlayback


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Child:
    def __init__(self, *args, **kwargs):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0


def wav_data(seconds=.05, rate=8000):
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(b"\x01\x00" * int(seconds * rate))
    return output.getvalue()


@pytest.fixture(autouse=True)
def quiet_audio(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(tones, "_folder", source)
    monkeypatch.setattr(tones, "_ffmpeg", [None])
    monkeypatch.setattr(tones, "find_player", lambda: "synthetic-player")
    monkeypatch.setattr(tones, "WindowsPlayback", Child)
    monkeypatch.setattr(tones, "render", lambda *a: np.array([0, 1, 0], dtype="<i2"))


def player(tmp_path, clock=None, popen=Child):
    return tones.Player(tmp_path / "cache", popen=popen, clock=clock or Clock())


def custom(name="fixture"):
    path = tones.folder() / (name + ".wav")
    path.write_bytes(wav_data())
    return path


def join(worker):
    threading.Thread.join(worker, 3)
    assert not worker.is_alive()


@pytest.mark.parametrize("failure", [ValueError("unreadable"), OSError("unavailable")])
def test_custom_failure_uses_fallback_and_obeys_cooldown(tmp_path, monkeypatch, failure):
    custom()
    clock = Clock()
    up = player(tmp_path, clock)
    attempts = []

    def fail(path, **kwargs):
        attempts.append(path)
        raise failure

    monkeypatch.setattr(tones, "read_sound", fail)
    fallback = up.path("my:fixture", "medium")
    assert fallback.name == "beep-medium.wav" and fallback.is_file()
    clock.now += tones.MY_RETRY_SECONDS - 1
    assert up.path("my:fixture", "medium") == fallback and len(attempts) == 1
    clock.now += 2
    assert up.path("my:fixture", "medium") == fallback and len(attempts) == 2
    assert up.audio_status()["custom_decode_failures"] == 2
    assert not up._custom_busy


def test_replaced_custom_file_bypasses_old_failure_cooldown(tmp_path, monkeypatch):
    source = custom()
    up = player(tmp_path)
    read = tones.read_sound
    monkeypatch.setattr(tones, "read_sound", lambda *a, **k: (_ for _ in ()).throw(ValueError("broken")))
    assert up.path("my:fixture", "high").name == "beep-high.wav"
    source.write_bytes(wav_data(.1))
    monkeypatch.setattr(tones, "read_sound", read)
    assert up.path("my:fixture", "high").name.startswith("my-v2-")


def test_busy_custom_preparation_uses_immediate_fallback_without_second_decoder(tmp_path, monkeypatch):
    custom()
    up = player(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = tones.wav_bytes
    calls = []

    def render(tone, volume, **kwargs):
        if tone.startswith(tones.MY):
            calls.append(tone)
            entered.set()
            assert release.wait(3)
            return wav_data()
        return original(tone, volume, **kwargs)

    monkeypatch.setattr(tones, "wav_bytes", render)
    worker = up.prepare([("my:fixture", "medium")])
    try:
        assert entered.wait(2)
        assert up.path("my:fixture", "high").name == "beep-high.wav"
        assert calls == ["my:fixture"]
    finally:
        release.set()
        join(worker)
        up.stop()


@pytest.mark.parametrize("mode", ["prepare", "play"])
def test_stop_keeps_retiring_worker_owned_and_prevents_replacement(tmp_path, monkeypatch, mode):
    custom()
    up = player(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def stalled(tone, volume, **kwargs):
        entered.set()
        assert release.wait(3)
        return wav_data()

    monkeypatch.setattr(tones, "wav_bytes", stalled)
    if mode == "prepare":
        worker = up.prepare([("my:fixture", "medium")])
    else:
        assert up.play("my:fixture", preview=True)
        worker = up._thread
    try:
        assert entered.wait(2)
        monkeypatch.setattr(worker, "join", lambda timeout=None: None)
        up.stop()
        assert (up._prepare_thread if mode == "prepare" else up._thread) is worker
        assert up.start() is False
        assert up.prepare([("blip", "medium")]) is None
        assert not up.play("blip", preview=True)
    finally:
        release.set()
        join(worker)
    assert up._thread is None and up._prepare_thread is None
    assert not up._custom_busy and not list((tmp_path / "cache").glob("my-v2-*.wav"))
    assert up.start()
    up.stop()


def test_hush_cancels_preparation_and_new_alerts_use_a_fresh_token(tmp_path, monkeypatch):
    custom()
    up = player(tmp_path)
    entered, cancelled = threading.Event(), threading.Event()
    original = tones.wav_bytes

    def prepare(tone, volume, *, cancel=None):
        if tone.startswith(tones.MY):
            entered.set()
            assert cancel.wait(3)
            cancelled.set()
            raise tones.SoundCancelled("stopped")
        return original(tone, volume)

    monkeypatch.setattr(tones, "wav_bytes", prepare)
    worker = up.prepare([("my:fixture", "medium"), ("ping", "medium")])
    try:
        assert entered.wait(2)
        up.hush()
        assert cancelled.wait(2)
        join(worker)
        assert not up._decode_stop.is_set()
        assert up.audio_status()["custom_decode_failures"] == 0
        assert not up._prepare_pending
        up.queue.request("new", ("blip", "medium"), 50, up.clock())
        assert up.step() == "new"
    finally:
        up.stop()


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_hush_sees_a_playback_launch_already_past_the_generation_check(tmp_path, monkeypatch, platform):
    entered, release, hushed = threading.Event(), threading.Event(), threading.Event()
    children, commands = [], []

    def launch(*args, **kwargs):
        commands.append((args, kwargs))
        entered.set()
        assert release.wait(3)
        child = Child()
        children.append(child)
        return child

    proxy = SimpleNamespace(**{name: getattr(os, name) for name in dir(os)})
    proxy.name, proxy.getuid = platform, lambda: 1000
    monkeypatch.setattr(tones, "os", proxy)
    monkeypatch.setattr(tones, "WindowsPlayback", launch)
    up = player(tmp_path, popen=launch)
    up.queue.request("fixture", ("blip", "medium"), 50, up.clock())
    worker = threading.Thread(target=up.step)
    hush = threading.Thread(target=lambda: (up.hush(), hushed.set()))
    try:
        worker.start()
        assert entered.wait(2)
        hush.start()
        assert not hushed.wait(.05), "hush returned while a previously accepted launch could still start"
        release.set()
        join(worker)
        join(hush)
        assert children[0].terminated and up._child is None
        if platform == "posix":
            assert commands[0][0][0][:2] == ["synthetic-player", "-q"]
            assert commands[0][1]["start_new_session"] is True
    finally:
        release.set()
        up.stop()


def test_prepare_queue_is_bounded_and_reuses_one_worker(tmp_path, monkeypatch):
    up = player(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def stalled(tone, volume, **kwargs):
        entered.set()
        assert release.wait(3)

    monkeypatch.setattr(up, "path", stalled)
    worker = up.prepare([("blip", "high")])
    try:
        assert entered.wait(2)
        assert up.prepare(("my:fixture%d" % i, "medium") for i in range(10000)) is worker
        assert len(up._prepare_pending) == tones.PREPARE_MAX
        assert up.prepare([("ping", "high")]) is worker
        assert len(up._prepare_pending) == tones.PREPARE_MAX
        monkeypatch.setattr(worker, "join", lambda timeout=None: None)
        up.stop()
        assert not up._prepare_pending
    finally:
        release.set()
        join(worker)


def test_cache_pruning_only_removes_generated_revisions_and_preserves_sources(tmp_path, monkeypatch):
    source = custom()
    before = source.read_bytes()
    up = player(tmp_path)
    up.directory.mkdir()
    monkeypatch.setattr(tones, "MY_LIMIT", 2)
    foreign = up.directory / "my-v2-personal.wav"
    foreign.write_bytes(b"user file")
    for i in range(12):
        (up.directory / ("my-v2-%016x-high.wav" % i)).write_bytes(wav_data())
    made = up.path("my:fixture", "medium")
    generated = [path for path in up.directory.iterdir() if tones._CUSTOM_CACHE.fullmatch(path.name)]
    assert len(generated) == tones.MY_LIMIT * len(tones.VOLUMES)
    assert made in generated and source.read_bytes() == before and foreign.read_bytes() == b"user file"


def test_cache_pruning_never_operates_in_the_users_source_folder(monkeypatch):
    monkeypatch.setattr(tones, "MY_LIMIT", 1)
    paths = [tones.folder() / ("my-v2-%016x-high.wav" % i) for i in range(8)]
    for path in paths:
        path.write_bytes(wav_data())
    tones.Player._trim_custom_cache(tones.folder(), paths[-1])
    assert all(path.is_file() for path in paths)


def test_custom_retry_bookkeeping_is_bounded(tmp_path):
    up = player(tmp_path)
    for i in range(tones.MY_LIMIT + 10):
        custom().write_bytes(b"invalid WAV" + bytes(i))
        assert up.path("my:fixture", "medium").name == "beep-medium.wav"
    assert len(up._custom_retry_at) <= tones.MY_LIMIT
    assert not up._custom_busy


class Decoder:
    def __init__(self, command, *, stdout, **kwargs):
        self.output, self.command = stdout, command
        self.returncode = None
        self.killed, self.waited = False, False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout):
        self.waited = True
        return self.returncode


@pytest.mark.parametrize("cancelled", [False, True])
def test_stalled_decoder_is_killed_reaped_and_uses_no_pipe_reader(tmp_path, monkeypatch, cancelled):
    path = tones.folder() / "fixture.mp3"
    path.write_bytes(b"synthetic input")
    monkeypatch.setattr(tones, "_ffmpeg", ["synthetic-ffmpeg"])
    monkeypatch.setattr(tones, "MY_DECODE_TIMEOUT", .03)
    cancel = threading.Event()
    children = []

    def start(*args, **kwargs):
        child = Decoder(*args, **kwargs)
        children.append(child)
        if cancelled:
            cancel.set()
        return child

    monkeypatch.setattr(tones.subprocess, "Popen", start)
    with pytest.raises(tones.SoundCancelled if cancelled else ValueError):
        tones.read_sound(path, cancel=cancel)
    child = children[0]
    assert child.killed and child.waited and child.output.closed
    assert child.output != subprocess.PIPE
    assert child.command[child.command.index("-fs") + 1] == str(tones.MY_BYTES)


@pytest.mark.parametrize("oversized", [False, True])
def test_decoder_output_is_validated_and_bounded(tmp_path, monkeypatch, oversized):
    path = tones.folder() / "fixture.mp3"
    path.write_bytes(b"synthetic input")
    monkeypatch.setattr(tones, "_ffmpeg", ["synthetic-ffmpeg"])
    monkeypatch.setattr(tones, "MY_BYTES", 1024)
    children = []

    def start(*args, **kwargs):
        child = Decoder(*args, **kwargs)
        child.output.write(b"x" * 1025 if oversized else wav_data())
        child.output.flush()
        child.returncode = 0
        children.append(child)
        return child

    monkeypatch.setattr(tones.subprocess, "Popen", start)
    if oversized:
        with pytest.raises(ValueError):
            tones.read_sound(path)
    else:
        assert 0 < len(tones.read_sound(path)) <= int(tones.RATE * tones.MY_SECONDS)
    assert children[0].waited and children[0].output.closed


def test_wav_duration_is_bounded_and_source_is_unchanged():
    path = custom()
    source = wav_data(9)
    path.write_bytes(source)
    assert len(tones.read_sound(path)) == int(tones.RATE * tones.MY_SECONDS)
    assert path.read_bytes() == source


def test_oversized_input_is_rejected_before_decoding(monkeypatch):
    path = custom()
    monkeypatch.setattr(tones, "MY_BYTES", 10)
    monkeypatch.setattr(tones, "read_wav", lambda *a: pytest.fail("Oversized file was decoded"))
    with pytest.raises(ValueError, match="too large"):
        tones.read_sound(path)


def test_missing_custom_choice_round_trips_and_legacy_categories_keep_it(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"drive_alert_sounds": {"axon": "my:missing", "tracker": "my:legacy"}}))
    cfg = config.load(path)
    assert cfg["drive_alert_sounds"]["axon"] == "my:missing"
    for kind in drive_watch.RENAMED["tracker"]:
        assert cfg["drive_alert_sounds"][kind] == "my:legacy"
    config.save(cfg, path)
    assert config.load(path)["drive_alert_sounds"] == cfg["drive_alert_sounds"]
    assert deskwatch.ReconSound(None).tone_for("axon", cfg) == "my:missing"


def test_real_settings_editor_keeps_missing_custom_choice_refreshes_and_previews(monkeypatch):
    app = QApplication.instance() or QApplication([])
    heard = []
    fake = SimpleNamespace(play=lambda *a, **k: heard.append((a, k)))
    dialog = settingspage.CheckEditor("Fixture", [("axon", "Camera")], ["axon"],
                                      sounds={"axon": "my:missing"}, player=fake)
    try:
        combo = dialog.tones["axon"]
        assert combo.currentData() == "my:missing" and "unavailable" in combo.currentText()
        custom("new file")
        dialog._refresh_sounds()
        assert combo.currentData() == "my:missing" and combo.findData("my:new file") >= 0
        dialog._preview(combo.currentData())
        assert heard == [(("my:missing", "medium"), {"preview": True})]
        combo.setCurrentIndex(combo.findData("my:new file"))
        (tones.folder() / "new file.wav").unlink()
        dialog._refresh_sounds()
        assert combo.currentData() == "my:new file" and "unavailable" in combo.currentText()
        dialog.accept()
        assert dialog.chosen() == ["axon"] and combo.currentData() == "my:new file"
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_settings_editor_reads_custom_choices_once_for_all_categories(monkeypatch):
    app = QApplication.instance() or QApplication([])
    reads = []
    original = tones.choices
    monkeypatch.setattr(tones, "choices", lambda: (reads.append(1), original())[1])
    kinds = [(kind, kind) for kind in drive_watch.TYPES]
    dialog = settingspage.CheckEditor("Fixture", kinds, [], sounds={})
    try:
        assert len(reads) == 1 and len(dialog.tones) == len(kinds)
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_windows_playback_wrapper_keeps_async_file_and_stop_semantics(tmp_path, monkeypatch):
    path = tmp_path / "fixture.wav"
    path.write_bytes(wav_data())
    calls = []
    fake = SimpleNamespace(SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4,
                           PlaySound=lambda *a: calls.append(a))
    monkeypatch.setitem(sys.modules, "winsound", fake)
    playback = WindowsPlayback(path)
    assert calls == [(str(path), 7)] and playback.poll() is None
    playback.terminate()
    assert playback.poll() == 0 and calls[-1] == (None, 0)


def test_windows_stop_failure_does_not_interrupt_player_shutdown(tmp_path, monkeypatch):
    path = tmp_path / "fixture.wav"
    path.write_bytes(wav_data())

    def play(path, flags):
        if path is None:
            raise RuntimeError("Synthetic Windows device failure")

    monkeypatch.setitem(sys.modules, "winsound", SimpleNamespace(
        SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4, PlaySound=play))
    up = player(tmp_path)
    up._child = WindowsPlayback(path)
    up.stop()
    assert up._child is None and up._stopping


def test_playback_failure_retries_with_cooldown_without_losing_request(tmp_path, monkeypatch):
    clock = Clock()
    attempts = []

    def launch(*args, **kwargs):
        attempts.append(args)
        if len(attempts) == 1:
            raise OSError("Synthetic unavailable device")
        return Child()

    monkeypatch.setattr(tones, "WindowsPlayback", launch)
    up = player(tmp_path, clock, launch)
    up.queue.request("fixture", ("blip", "medium"), 50, clock())
    assert up.step() is None and up.failures == 1 and "fixture" in up.queue.pending
    assert up.step() is None and len(attempts) == 1
    clock.now += tones.RETRY_SECONDS[0]
    assert up.step() == "fixture" and len(attempts) == 2
    up.stop()


def test_preemption_waits_for_retiring_backend_and_stop_kills_it(tmp_path, monkeypatch):
    children = []

    class Retiring(Child):
        killed = False

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True
            self.returncode = -9

    def launch(*args, **kwargs):
        child = Retiring()
        children.append(child)
        return child

    monkeypatch.setattr(tones, "WindowsPlayback", launch)
    up = player(tmp_path, popen=launch)
    up.queue.request("ordinary", ("blip", "medium"), 50, up.clock())
    assert up.step() == "ordinary"
    up.queue.request("urgent", ("ping", "medium"), tones.PREEMPT, up.clock())
    assert up.step() is None and children[0].terminated
    assert len(children) == 1 and "urgent" in up.queue.pending
    assert up.step() is None and len(children) == 1
    children[0].returncode = 0
    assert up.step() == "urgent" and len(children) == 2
    up.stop()
    assert children[1].killed and children[1].poll() is not None


def test_stubborn_retiring_backend_cannot_keep_expired_queue_polling_forever(tmp_path):
    up = player(tmp_path)
    child = SimpleNamespace(poll=lambda: None, terminate=lambda: None)
    up._child = child
    up._end_child()
    up.queue.request("fixture", ("blip", "medium"), 50, up.clock())
    up.clock.now += tones.EXPIRE_SECONDS + 1
    assert up.step() is None and not up.queue.pending
    assert up._retiring_child is child
    up.stop()


def test_hush_between_selection_and_preparation_cannot_use_new_decode_token(tmp_path, monkeypatch):
    custom()
    up = player(tmp_path)
    old_path = up.path
    calls = []

    def delayed(tone, volume, **kwargs):
        up.hush()
        calls.append(kwargs["cancel"])
        return old_path(tone, volume, **kwargs)

    monkeypatch.setattr(up, "path", delayed)
    monkeypatch.setattr(tones, "wav_bytes", lambda *a, **k: pytest.fail("Cancelled request decoded a sound"))
    up.queue.request("fixture", ("my:fixture", "medium"), 50, up.clock())
    assert up.step() is None and calls[0].is_set()
    assert not up._decode_stop.is_set() and up.played == 0
