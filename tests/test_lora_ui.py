"""The LoRa page: the demo town mesh on the map and in the lists, at 960x600 and turned to portrait."""

import os
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from quartermaster import config, hardware

from qmdesk.core import Controller


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def drive(ctl, seconds):
    """Move the demo car and let the demo mesh be heard, faster than real time."""
    start = ctl.gps.t0
    for i in range(int(seconds)):
        ctl.gps.t0 = start - i * 4
        ctl.demo_lora.step()
    ctl.gps.t0 = start


def pump(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def test_lora_page_maps_and_lists_the_mesh_at_960x600(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    drive(ctl, 120)
    window.open_page("LoRa")
    page = window.pages["LoRa"]
    window.refresh()
    pump(app)
    window.refresh()
    st = ctl.lora.status()
    assert st["live"] >= 5 and st["placed"] >= 4 and st["packets"] > 20
    assert page.table.rowCount() == st["live"]
    assert page.map.rows and all(r["live"] for r in page.map.rows)
    assert page.split.orientation() == Qt.Orientation.Horizontal
    assert page.table.horizontalScrollBar().maximum() == 0
    # Picking a node shows where it is and where it was heard from.
    page._picked(0, 0)
    assert page.map.selected == page.keys[0]
    assert page.detail.text().count("<br>") >= 2
    # The radio's own list joins in when asked.
    page.scope.setCurrentIndex(1)
    assert page.table.rowCount() >= st["live"]
    page.scope.setCurrentIndex(0)
    page.network.setCurrentIndex(2)
    assert all(ctl.lora.node(k)["network"] == "meshcore" for k in page.keys)
    page.network.setCurrentIndex(0)
    page.tabs.setCurrentIndex(1)
    window.refresh()
    assert page.packets.rowCount() > 20
    # Nothing new heard: the list is left as it is, not built again each second.
    first, heard = page.packets.item(0, 0), ctl.lora.total
    window.refresh()
    assert page.packets.item(0, 0) is first or ctl.lora.total != heard   # the demo may have heard one just now
    page.tabs.setCurrentIndex(4)
    window.refresh()
    assert "Heltec V3" in page.radio_text.text() and "LongFast" in page.radio_text.text()
    page.radios_tab.which.setCurrentIndex(page.radios_tab.which.findData(ctl.demo_lora.radio.real))
    window.refresh()
    assert page.radios_tab.preset.currentText() == "LongFast" and page.radios_tab.transmit.isChecked()
    window.open_page("Hardware")
    window.refresh()
    assert "LoRa: Heltec V3" in window.pages["Hardware"].lora.text()
    # Listening off lets go of the radio and closes the log.
    window.open_page("LoRa")
    page.toggle()
    assert not ctl.lora.enabled and not ctl.lora.status()["radios"]
    assert list((tmp_path / "logs").glob("quartermaster_*.lora.jsonl"))
    assert list((tmp_path / "logs").glob("quartermaster_*.mesh.json.gz"))
    window.refresh()
    assert "Listen" in page.state.text()
    window.close()
    ctl.close()


def test_lora_page_stacks_itself_when_turned_to_portrait(app, tmp_path):
    from qmdesk.lorapage import LoraPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    drive(ctl, 60)
    page = LoraPage(ctl)
    page.actions()
    page.resize(560, 960)
    page.show()
    pump(app)
    page.refresh()
    assert page.split.orientation() == Qt.Orientation.Vertical
    assert page.map.height() > 250 and page.table.height() > 150
    assert page.table.horizontalScrollBar().maximum() == 0
    assert not page.legend.isVisible()
    page.resize(1100, 640)
    pump(app)
    assert page.split.orientation() == Qt.Orientation.Horizontal
    page.close()
    ctl.close()


def test_a_lora_radio_is_never_offered_for_flashing(tmp_path):
    from qmdesk.devices import flash_targets

    class Watch:
        serial_ports = [{"name": "ttyUSB0", "path": "/dev/ttyUSB0", "real": "/dev/ttyUSB0", "native": False,
                         "usb_id": "10c4:ea60"}]
    assert flash_targets(None, Watch())
    hardware.mark_port("/dev/ttyUSB0", "lora")
    try:
        assert flash_targets(None, Watch()) == []
    finally:
        hardware.mark_port("/dev/ttyUSB0", None)


def test_messages_and_radio_settings_from_the_lora_page(app, tmp_path):
    from qmdesk.lorapage import LoraPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    drive(ctl, 60)
    page = LoraPage(ctl)
    page.actions()
    page.resize(900, 1100)                  # stacked: the list and the chat side by side under the map
    page.show()
    page.tabs.setCurrentIndex(2)
    pump(app)
    page.refresh()
    msgs = page.messages
    assert msgs.list_pane.isVisible() and msgs.chat_pane.isVisible() and not msgs.b_back.isVisible()
    convs = ctl.lora.conversations()
    longfast = next(c["id"] for c in convs if c["label"] == "# LongFast")
    msgs.choose(longfast)
    assert msgs.title.text() == "# LongFast" and "default key" in msgs.subtitle.text()
    assert len(msgs.chat.messages) >= 3 and msgs.chat.height() > 100
    assert not msgs.b_send.isEnabled()                      # nothing typed yet
    msgs.entry.setText("Heading to the water tower")
    assert msgs.b_send.isEnabled() and msgs.counter.text() == "26/200"
    msgs.send()
    assert msgs.entry.text() == "" and msgs.chat.messages[-1]["status"] == "sending"
    ctl.demo_lora.radio._later = [(0, *item[1:]) for item in ctl.demo_lora.radio._later]
    ctl.demo_lora.step()
    page.refresh()
    assert msgs.chat.messages[-1]["status"] == "heard"
    assert page.tabs.tabText(2) == "Messages"               # read here, so nothing new
    # Message a node from its details.
    page.tabs.setCurrentIndex(0)
    page.refresh()
    key = next(k for k in page.keys if k[0] == "meshtastic")
    page.select(key)
    assert "Message" in page.detail.text()
    page._detail_link("message")
    assert page.tabs.currentIndex() == 2 and msgs.current().endswith(":direct:" + key[1])
    page.refresh()
    assert msgs.title.text().startswith("@ ") and msgs.b_forget.isVisible()
    # The radio's preset, from the Radio tab.
    page.tabs.setCurrentIndex(4)
    page.refresh()
    radio_tab = page.radios_tab
    radio_tab.which.setCurrentIndex(radio_tab.which.findData(ctl.demo_lora.radio.real))
    page.refresh()
    radio_tab.preset.setCurrentIndex(radio_tab.preset.findData(9))
    assert radio_tab.apply()
    page.refresh()
    assert ctl.demo_lora.radio.channels[0]["name"] == "LongTurbo" and "LongTurbo" in page.radio_text.text()
    assert radio_tab.scroll.horizontalScrollBar().maximum() == 0
    # Turning transmit off stops sending, and says why.
    radio_tab.transmit.setChecked(False)
    assert radio_tab.apply()
    page.tabs.setCurrentIndex(2)
    msgs.choose(longfast)
    assert not msgs.entry.isEnabled() and "Transmit is off" in msgs.b_send.toolTip()
    page.close()
    ctl.close()
