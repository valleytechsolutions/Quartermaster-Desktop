"""Independent real-widget messaging checks using in-memory radio transports only."""
import struct
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qmdesk import lora
from qmdesk.loramessages import MessagesTab
from test_lora import FakePort, fix, from_radio, meshtastic_device, packet, plug, refuse
from test_lora_messaging import companion, mc_frame, plug_meshcore, ready, to_radio_frames


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["meshtastic", "meshcore"])
def chat(request, app, tmp_path, monkeypatch):
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, tcp_factory=refuse,
                   sys_usb=tmp_path / "no-usb", sys_tty=tmp_path / "no-tty",
                   messages_path=tmp_path / "messages.json")
    sent = []
    if request.param == "meshtastic":
        port = FakePort(meshtastic_device)
        radio = plug(hub, port)
        ready(radio)
        radio.lora["transmit"] = True
    else:
        port = FakePort(companion(sent))
        radio = plug_meshcore(hub, port)
        ready(radio, 30)
    tab = MessagesTab(SimpleNamespace(lora=hub))
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *error: errors.append(error))
    conv = hub.conv_id(radio, "channel", 0)
    tab.resize(1000, 700)
    tab.show()
    tab.choose(conv)
    app.processEvents()
    port.written.clear()
    sent.clear()
    try:
        yield SimpleNamespace(hub=hub, radio=radio, port=port, sent=sent, tab=tab,
                              conv=conv, errors=errors, network=request.param)
        assert not errors, [str(error[1]) for error in errors]
    finally:
        tab.close()
        tab.deleteLater()
        QCoreApplication.sendPostedEvents(tab, QEvent.Type.DeferredDelete)
        for value in list(hub.radios.values()):
            value.stop()


def readonly(chat):
    if chat.network == "meshtastic":
        chat.radio.lora["transmit"] = False
    else:
        chat.radio.receive_only = True


def outgoing_frames(chat):
    if chat.network == "meshtastic":
        return sum(1 for frame in to_radio_frames(chat.port) if 1 in frame)
    return sum(frame[0] in (lora.MC_SEND_CHANNEL_TXT, lora.MC_SEND_TXT) for frame in chat.sent)


def test_click_rechecks_changed_transmit_policy_and_preserves_draft(chat, app):
    chat.tab.entry.setText("Keep this draft")
    assert chat.tab.b_send.isEnabled()
    readonly(chat)  # The next UI refresh has not happened yet.
    QTest.mouseClick(chat.tab.b_send, Qt.MouseButton.LeftButton)
    app.processEvents()
    ready(chat.radio, 10)
    assert chat.hub.thread(chat.conv) == []
    assert outgoing_frames(chat) == 0
    assert chat.tab.entry.text() == "Keep this draft"
    assert not chat.tab.b_send.isEnabled()
    assert not chat.tab.entry.isEnabled()
    assert "transmit is off" in chat.tab.note.text().lower() or "receive only" in chat.tab.note.text().lower()


def test_enter_cannot_bypass_utf8_limit_and_exact_limit_click_submits_once(chat, app):
    room = chat.hub._room(chat.radio, "channel")
    too_long = "é" * (room // 2 + 1)
    chat.tab.entry.setText(too_long)
    assert not chat.tab.b_send.isEnabled()
    QTest.mouseClick(chat.tab.b_send, Qt.MouseButton.LeftButton)
    chat.tab.entry.setFocus()
    QTest.keyClick(chat.tab.entry, Qt.Key.Key_Return)
    app.processEvents()
    ready(chat.radio, 10)
    assert not chat.hub.thread(chat.conv) and outgoing_frames(chat) == 0
    assert chat.tab.entry.text() == too_long
    assert "too long" in chat.tab.note.text().lower()
    allowed = "é" * (room // 2) + ("x" if room % 2 else "")
    assert len(allowed.encode("utf-8")) == room
    chat.tab.entry.setText(allowed)
    assert chat.tab.b_send.isEnabled()
    QTest.mouseClick(chat.tab.b_send, Qt.MouseButton.LeftButton)
    QTest.keyClick(chat.tab.entry, Qt.Key.Key_Return)
    app.processEvents()
    ready(chat.radio, 10)
    assert len(chat.hub.thread(chat.conv)) == 1
    assert chat.hub.thread(chat.conv)[0]["text"] == allowed
    assert outgoing_frames(chat) == 1
    assert chat.tab.entry.text() == ""


def test_receive_only_chat_still_displays_incoming_text_without_transmitting(chat, app):
    readonly(chat)
    chat.tab.refresh()
    if chat.network == "meshtastic":
        chat.port.feed(from_radio(packet(1, b"Synthetic inbound")))
    else:
        frame = bytes([lora.MC_CHANNEL_MSG3, 24, 0, 0, 0, 1, 0]) + struct.pack("<I", int(time.time())) + \
            b"Peer: Synthetic inbound"
        chat.port.feed(mc_frame(frame))
    ready(chat.radio, 15)
    chat.tab.refresh()
    app.processEvents()
    assert chat.tab.chat.messages[-1]["text"] == "Synthetic inbound"
    assert chat.tab.chat.messages[-1]["dir"] == "in"
    assert chat.tab.chat.messages[-1]["status"] == "received"
    assert not chat.tab.entry.isEnabled() and not chat.tab.b_send.isEnabled()
    assert chat.hub.unread.get(chat.conv, 0) == 0  # Visible conversation was read.
    assert outgoing_frames(chat) == 0


@pytest.mark.parametrize("write_before_unplug", [False, True])
def test_serial_meshtastic_pending_disconnect_is_uncertain_not_failed(app, tmp_path, write_before_unplug):
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, tcp_factory=refuse,
                   sys_usb=tmp_path / "no-usb", sys_tty=tmp_path / "no-tty",
                   messages_path=tmp_path / "messages.json")
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    ready(radio)
    radio.lora["transmit"] = True
    tab = MessagesTab(SimpleNamespace(lora=hub))
    conv = hub.conv_id(radio, "channel", 0)
    try:
        tab.resize(1000, 700)
        tab.show()
        tab.choose(conv)
        tab.entry.setText("Synthetic pending delivery")
        port.written.clear()
        QTest.mouseClick(tab.b_send, Qt.MouseButton.LeftButton)
        if write_before_unplug:
            radio.step()
        assert sum(1 for frame in to_radio_frames(port) if 1 in frame) == int(write_before_unplug)
        hub.lost(radio)
        tab.refresh()
        app.processEvents()
        row = hub.thread(conv)[-1]
        assert row["status"] == "unconfirmed"
        assert "confirmed" in row["detail"]
        assert "Delivery unconfirmed" in tab.chat._meta(row)[0]
        assert "Not sent" not in tab.chat._meta(row)[0]
        assert not tab.b_send.isEnabled()
    finally:
        tab.close()
        tab.deleteLater()
        QCoreApplication.sendPostedEvents(tab, QEvent.Type.DeferredDelete)
        radio.stop()
