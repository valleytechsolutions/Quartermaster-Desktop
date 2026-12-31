"""Exercise the real Qt send controls without opening a physical radio."""

import os
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk.core import Controller
from qmdesk.loramessages import MessagesTab


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("network", ["meshtastic", "meshcore"])
@pytest.mark.parametrize("control", ["mouse", "enter"])
def test_send_controls_submit_draft_once(app, tmp_path, monkeypatch, network, control):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    tab = MessagesTab(ctl)
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *error: errors.append(error))
    try:
        tab.resize(1000, 700)
        tab.show()
        conv = next(c for c in ctl.lora.conversations()
                    if c["network"] == network and c["kind"] == "channel" and c["can_send"])
        tab.choose(conv["id"])
        text = "Local UI regression test"
        before = len(ctl.lora.thread(conv["id"]))
        tab.entry.setText(text)
        app.processEvents()
        assert tab.b_send.isEnabled()
        if control == "mouse":
            QTest.mouseClick(tab.b_send, Qt.MouseButton.LeftButton)
        else:
            tab.entry.setFocus()
            QTest.keyClick(tab.entry, Qt.Key.Key_Return)
        app.processEvents()
        assert not errors, [str(error[1]) for error in errors]
        messages = ctl.lora.thread(conv["id"])
        assert len(messages) == before + 1
        assert messages[-1]["text"] == text
        assert messages[-1]["dir"] == "out"
        assert messages[-1]["status"] == "sending"
        assert tab.entry.text() == ""
        assert not tab.b_send.isEnabled()
        # The now-empty composer must not submit a duplicate from either control.
        QTest.mouseClick(tab.b_send, Qt.MouseButton.LeftButton)
        QTest.keyClick(tab.entry, Qt.Key.Key_Return)
        assert len(ctl.lora.thread(conv["id"])) == before + 1
        assert not errors
    finally:
        tab.close()
        tab.deleteLater()
        ctl.close()
