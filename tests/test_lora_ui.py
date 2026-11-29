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
    page.tabs.setCurrentIndex(2)
    window.refresh()
    assert "Heltec V3" in page.radio_text.text() and "silent" in page.radio_text.text()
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
