"""USB-SPI discovery and explicit companion TCP sessions, using no radio hardware."""

from contextlib import contextmanager
import socket
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from qmdesk import lora
from quartermaster import winsdr
from test_lora import FakePort, meshcore_device, meshtastic_device
from test_lora_messaging import companion, mc_frame, ready, to_radio_frames


def test_windows_spi_discovery_keeps_driverless_bridges_visible(monkeypatch):
    monkeypatch.setattr(lora, "WINDOWS", True)
    records = [dict(usb_id="1a86:5512", label="MESHSTICK 1262", port="USB\\BRIDGE_A", serial="A",
                    driver="", problem=28, ready=False, location="USB1"),
               dict(usb_id="1a86:5512", label="USB2.0-Ser!", port="USB\\BRIDGE_B", serial="B",
                    driver="WinUSB", problem=0, ready=True),
               dict(usb_id="2e8a:000a", label="Serial companion", port="COM55")]
    monkeypatch.setattr(winsdr, "usb_devices", lambda: records)
    found = lora.spi_sticks()
    assert len(found) == 2
    assert found[0]["label"] == "Elecrow MeshStick" and found[0]["problem"] == 28
    assert found[0]["config"] == "lora-usb-meshstick-1262.yaml" and not found[0]["ready"]
    assert found[1]["serial"] == "B" and not found[1]["known"]
    assert all(row["platform"] == "windows" for row in found)


def test_windows_daemon_status_does_not_run_linux_commands(monkeypatch):
    monkeypatch.setattr(lora, "WINDOWS", True)
    def forbidden(*args, **kwargs):
        pytest.fail("Native Windows must not query systemctl or meshtasticd executables")
    assert lora.meshtasticd_installed(forbidden) is None
    assert lora.meshtasticd_running(forbidden) is None


@pytest.mark.parametrize("text,expected", [
    ("host", ("meshtastic", "host", 4403, "host:4403")),
    ("tcp:host:4404", ("meshtastic", "host", 4404, "host:4404")),
    ("meshtastic://host", ("meshtastic", "host", 4403, "host:4403")),
    ("meshcore://host", ("meshcore", "host", 5000, "meshcore://host:5000")),
    ("meshcore-listen://host", ("meshcore", "host", 5000, "meshcore-listen://host:5000")),
    ("meshcore://[::1]:5001", ("meshcore", "::1", 5001, "meshcore://[::1]:5001")),
    ("[::1]", ("meshtastic", "::1", 4403, "[::1]:4403")),
])
def test_companion_endpoint_protocol_is_explicit(text, expected):
    assert lora._endpoint(text) == expected


@pytest.mark.parametrize("text", ["", None, 123, "raw://host:5000", "http://host", "meshcore://",
                                 "meshcore://host:0", "host:65536", "host/path", "bad host", "::1",
                                 "meshcore://[::1]extra", "user@host"])
def test_non_companion_or_malformed_endpoints_are_rejected(text):
    assert lora._endpoint(text) is None


@contextmanager
def companion_server(reply):
    """A loopback frame server with fragmented replies, never a physical transport."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    errors = []
    done = threading.Event()
    def run():
        try:
            with listener.accept()[0] as connection:
                connection.settimeout(0.1)
                pending = bytearray()
                while not done.is_set():
                    try:
                        data = connection.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    pending.extend(data)
                    while len(pending) >= 3:
                        assert pending[0] == 0x3C  # MeshCore companion framing, never raw modem commands.
                        size = struct.unpack("<H", pending[1:3])[0] + 3
                        if len(pending) < size:
                            break
                        frame = bytes(pending[:size])
                        del pending[:size]
                        response = reply(frame)
                        if response is None:
                            return
                        if response:
                            connection.sendall(response[:2])
                            connection.sendall(response[2:])
        except OSError as exc:
            if not done.is_set():
                errors.append(exc)
        except Exception as exc:
            errors.append(exc)
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        yield listener.getsockname()[1]
    finally:
        done.set()
        listener.close()
        worker.join(4)
        assert not worker.is_alive()
        assert not errors


def test_meshcore_tcp_session_syncs_and_sends_channel_text(tmp_path):
    sent = []
    reply = companion(sent)
    message = bytes([lora.MC_CHANNEL_MSG3, 24, 0, 0, 0, 1, 0]) + struct.pack("<I", int(time.time())) + \
        b"Desk: local fixture"
    companion.queue[id(sent)] = [message]
    try:
        with companion_server(reply) as port:
            hub = lora.Hub(tmp_path, threads=False)
            name = hub.add_host("meshcore://127.0.0.1:%d" % port)
            assert hub.probe_host(name)
            radio = hub.radios["tcp:" + name]
            try:
                ready(radio, 22)
                assert radio.networked and radio.kind == lora.MESHCORE
                assert radio.channels[0]["name"] == "Public"
                conversation = hub.conv_id(radio, "channel", 0)
                assert hub.thread(conversation)[-1]["text"] == "local fixture"
                assert all(frame[0] in lora.MC_SAFE for frame in sent)
                assert hub.send(conversation, "synthetic reply")[0]
                ready(radio, 6)
                assert hub.thread(conversation)[-1]["status"] == "sent"
                assert len([f for f in sent if f[0] == lora.MC_SEND_CHANNEL_TXT]) == 1
                ok, why = hub.apply(radio.real, freq=910.525, bw=62.5, sf=7, cr=5)
                assert not ok and "companion host" in why
                assert not any(frame[0] == lora.MC_SET_RADIO for frame in sent)
            finally:
                hub.stop()
    finally:
        companion.queue.pop(id(sent), None)


def test_raw_tcp_service_is_not_accepted_as_a_companion(tmp_path):
    with companion_server(lambda frame: None) as port:
        hub = lora.Hub(tmp_path, threads=False)
        assert not hub.probe_host("meshcore://127.0.0.1:%d" % port)
        assert not hub.radios
        assert hub.host_errors


def test_tcp_companion_send_refusal_is_failed_not_acknowledged(tmp_path):
    sent = []
    normal = companion(sent)
    def refusing(frame):
        reply = normal(frame)
        return mc_frame(bytes([lora.MC_ERR, 1])) if frame[3] == lora.MC_SEND_CHANNEL_TXT else reply
    with companion_server(refusing) as port:
        hub = lora.Hub(tmp_path, threads=False)
        assert hub.probe_host("meshcore://127.0.0.1:%d" % port)
        radio = next(iter(hub.radios.values()))
        try:
            ready(radio, 22)
            conversation = hub.conv_id(radio, "channel", 0)
            assert hub.send(conversation, "refused fixture")[0]
            ready(radio, 6)
            assert hub.thread(conversation)[-1]["status"] == "failed"
            assert len([f for f in sent if f[0] == lora.MC_SEND_CHANNEL_TXT]) == 1
        finally:
            hub.stop()


def test_stop_during_tcp_handshake_closes_late_connection(tmp_path):
    hub = lora.Hub(tmp_path, threads=False)
    def reply(frame):
        hub._stop.set()
        return meshcore_device(frame)
    port = FakePort(reply)
    hub.tcp_factory = lambda host, number: port
    assert not hub.probe_host("meshcore://test")
    assert port.closed and not hub.radios


def test_removing_host_during_handshake_does_not_resurrect_connection(tmp_path):
    hub = lora.Hub(tmp_path, threads=False)
    name = hub.add_host("meshcore://test")
    def reply(frame):
        hub.remove_host(name)
        return meshcore_device(frame)
    port = FakePort(reply)
    hub.tcp_factory = lambda host, number: port
    assert not hub.probe_host(name)
    assert port.closed and not hub.radios and not hub.hosts


def test_tcp_disconnect_is_idempotent_and_old_worker_cannot_back_off_replacement(tmp_path):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshcore_device))
    name = "meshcore://test:5000"
    assert hub.probe_host(name)
    old = hub.radios["tcp:" + name]
    old.stop()
    hub.lost(old)
    first = dict(hub._host_drops)
    hub.lost(old)
    assert dict(hub._host_drops) == first
    assert hub.probe_host(name)
    current = hub.radios[old.real]
    hub.lost(old)
    assert hub.radios[old.real] is current and dict(hub._host_drops) == first
    hub.stop()


def test_tcp_disconnect_leaves_pending_delivery_unconfirmed_without_resending(tmp_path):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshtastic_device))
    assert hub.probe_host(lora.DAEMON)
    radio = hub.radios["tcp:" + lora.DAEMON]
    port = radio.port
    try:
        ready(radio)
        radio.lora["transmit"] = True
        conversation = hub.conv_id(radio, "channel", 0)
        assert hub.send(conversation, "synthetic pending delivery")[0]
        radio.flush()
        assert len([f for f in to_radio_frames(port) if 1 in f]) == 1
        radio.stop()
        hub.lost(radio)
        message = hub.thread(conversation)[-1]
        assert message["status"] == "unconfirmed"
        assert "companion connection" in message["detail"] and "unplugged" not in message["detail"]
        # A fresh companion session never resends an uncertain message.
        assert hub.probe_host(lora.DAEMON)
        replacement = hub.radios[radio.real]
        ready(replacement)
        assert not replacement.pending and not replacement.outbox
        assert not [f for f in to_radio_frames(replacement.port) if 1 in f]
        assert hub.thread(conversation)[-1] == message
    finally:
        hub.stop()


def test_extended_tcp_disconnect_backoff_stays_bounded_without_overflow(tmp_path, monkeypatch):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshcore_device))
    name = "meshcore://test:5000"
    assert hub.probe_host(name)
    radio = hub.radios["tcp:" + name]
    monkeypatch.setattr(lora.time, "monotonic", lambda: 1000.0)
    hub._host_drops[radio.real] = 1024
    try:
        radio.stop()
        hub.lost(radio)
        assert hub._host_tries[radio.real] == 1000.0 + lora.DROP_MAX_SECONDS
        assert "one app at a time" in hub.host_errors[name]
    finally:
        hub.stop()


@pytest.mark.parametrize("waiting,deadline", [("send_channel", 35.0), ("send_direct", 35.0), ("radio", 8.0)])
def test_meshcore_timeout_closes_fifo_before_any_late_reply_can_confirm_a_new_send(tmp_path, waiting, deadline):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshcore_device))
    name = "meshcore://test:5000"
    assert hub.probe_host(name)
    radio = hub.radios["tcp:" + name]
    port = radio.port
    deliveries = []
    hub.delivery = lambda *args: deliveries.append(args)
    radio._queue.clear()
    radio._waiting = ((waiting, "first"), 100.0)
    radio._queue.append((bytes([lora.MC_SEND_CHANNEL_TXT]), ("send_channel", "second"), True))
    radio._acks[123] = ("awaiting-peer", 1000.0)
    before = list(port.written)
    radio._pump(100.0 + deadline + .01)
    assert port.closed and radio.port is None and radio.state == lora.GONE
    assert radio.real not in hub.radios
    assert not radio._queue and radio._waiting is None and not radio._acks
    assert port.written == before
    expected = [("second", "failed"), ("awaiting-peer", "unconfirmed")]
    if waiting.startswith("send_"):
        expected.insert(0, ("first", "unconfirmed"))
    assert [(token, status) for token, status, _ in deliveries] == expected
    saved = list(deliveries)
    radio.handle(bytes([lora.MC_OK]))
    radio.handle(bytes([lora.MC_SENT, 0]) + struct.pack("<II", 123, 1000))
    radio.handle(bytes([lora.MC_PUSH_CONFIRMED]) + struct.pack("<I", 123))
    assert deliveries == saved
    assert hub.probe_host(name)
    replacement = hub.radios[radio.real]
    assert not any(tag[0].startswith("send_") for _, tag, _ in replacement._queue)
    hub.stop()


def test_meshcore_slow_network_send_can_finish_before_its_extended_deadline(tmp_path):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshcore_device))
    assert hub.probe_host("meshcore://test")
    radio = next(iter(hub.radios.values()))
    deliveries = []
    hub.delivery = lambda *args: deliveries.append(args)
    radio._queue.clear()
    radio._waiting = (("send_channel", "first"), 100.0)
    radio._pump(109.0)
    assert radio.port is not None and radio._waiting
    radio.handle(bytes([lora.MC_OK]))
    assert deliveries == [("first", "sent", "")]
    hub.stop()


def test_meshcore_disconnect_resolves_inflight_queued_and_peer_ack_separately(tmp_path):
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(meshcore_device))
    assert hub.probe_host("meshcore://test")
    radio = next(iter(hub.radios.values()))
    deliveries = []
    hub.delivery = lambda *args: deliveries.append(args)
    radio._queue.clear()
    radio._waiting = (("send_direct", "inflight"), 100.0)
    radio._queue.append((bytes([lora.MC_SEND_CHANNEL_TXT]), ("send_channel", "queued"), True))
    radio._acks[123] = ("peer-ack", 1000.0)
    radio.stop()
    hub.lost(radio)
    assert [(token, status) for token, status, _ in deliveries] == [
        ("inflight", "unconfirmed"), ("queued", "failed"), ("peer-ack", "unconfirmed")]
    assert "not sent" in deliveries[1][2]


def test_saved_companion_hosts_keep_protocol_and_deduplicate(tmp_path):
    hub = lora.Hub(tmp_path, threads=False, hosts=["host", "host:4403", "meshcore://host", "raw://host"])
    assert hub.hosts == ["host:4403", "meshcore://host:5000"]
    assert hub.add_host("meshcore://host:5000") == hub.hosts[1]
    assert len(hub.hosts) == 2
    hub.remove_host(hub.hosts[1])
    assert hub.hosts == ["host:4403"]


def test_receive_only_companion_blocks_messages_and_action_queue(tmp_path):
    sent = []
    hub = lora.Hub(tmp_path, threads=False, tcp_factory=lambda *args: FakePort(companion(sent)))
    name = hub.add_host("meshcore-listen://test")
    assert hub.probe_host(name)
    radio = hub.radios["tcp:" + name]
    try:
        ready(radio, 30)
        assert radio.info()["receive_only"] and not radio.can_send()[0]
        conv = hub.conv_id(radio, "channel", 0)
        ok, reason = hub.send(conv, "not transmitted")
        assert not ok and "receive only" in reason and not hub.thread(conv)
        for action in (lambda: radio.send_text("test", "channel", 0, "not transmitted"),
                       lambda: radio.announce(), lambda: radio.set_identity("New Name"),
                       lambda: radio.set_channel(1, "test", bytes(16)),
                       lambda: radio._cmd(bytes([lora.MC_SEND_ADVERT, 1]), ("advert",), True)):
            with pytest.raises(ValueError, match="receive only"):
                action()
        ready(radio, 4)
        assert {frame[0] for frame in sent} <= lora.MC_SAFE
        # Changing the policy replaces the saved connection instead of opening competing clients.
        assert hub.add_host("meshcore://test") == "meshcore://test:5000"
        assert hub.hosts == ["meshcore://test:5000"] and not hub.radios
    finally:
        hub.stop()


def test_windows_setup_is_information_only_and_explains_driverless_bridge(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from qmdesk import meshsetup
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(lora, "WINDOWS", True)
    def forbidden(*args, **kwargs):
        pytest.fail("Windows guide must not create a process or query pkexec")
    monkeypatch.setattr(meshsetup, "QProcess", forbidden)
    dialog = meshsetup.SetupDialog(which=forbidden)
    try:
        assert dialog.proc is None
        assert "Code 28" in dialog.intro.text() and "WSL 2" in dialog.intro.text()
        assert meshsetup.command().startswith("https://meshtastic.org/")
        assert "sudo" not in dialog.log.toPlainText()
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_windows_stick_ui_explains_bridge_without_claiming_native_readiness(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication
    from qmdesk.loratabs import RadioTab
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(lora, "WINDOWS", True)
    hub = lora.Hub(tmp_path, threads=False)
    saved = {}
    widget = RadioTab(SimpleNamespace(lora=hub, prefs=SimpleNamespace(set=lambda key, value: saved.update({key: value}))))
    try:
        state = hub.status()
        state["sticks"] = [dict(label="Elecrow MeshStick", known=True, problem=28)]
        state["daemon"] = {"platform": "windows", "installed": None, "running": None}
        widget._fill_sticks(state)
        assert "Code 28" in widget.stick_text.text() and "USB-to-SPI" in widget.stick_text.text()
        assert "Windows bridge guide" == widget.b_setup.text()
        widget.host_mode.setCurrentIndex(widget.host_mode.findData("meshcore-listen"))
        widget.host.setText("127.0.0.1")
        widget.add_host()
        assert saved["lora_hosts"] == ["meshcore-listen://127.0.0.1:5000"]
    finally:
        widget.close()
        widget.deleteLater()
        app.processEvents()
