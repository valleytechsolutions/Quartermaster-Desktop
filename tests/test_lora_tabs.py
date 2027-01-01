"""The LoRa page's Messages (Chats, You, Channels) and Capture tabs, with the demo's Meshtastic radio, MeshCore
companion and LoRaPipe sniffer, and every one of them fitting every screen shape."""

import os
import time

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import lora, meshdecode
from qmdesk.core import Controller


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def pump(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def drive(ctl, steps):
    start = ctl.gps.t0
    for i in range(steps):
        ctl.gps.t0 = start - i * 4
        ctl.demo_lora.step()
    ctl.gps.t0 = start


@pytest.fixture
def page(app, tmp_path):
    from qmdesk.lorapage import LoraPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    drive(ctl, 40)
    page = LoraPage(ctl)
    page.actions()
    page.resize(900, 1100)
    page.show()
    page.tabs.setCurrentIndex(2)
    pump(app)
    page.refresh()
    yield page
    page.close()
    page.deleteLater()
    ctl.close()


def conv_of(hub, label, kind="channel"):
    return next(c for c in hub.conversations() if c["label"] == label and c["kind"] == kind)


def test_the_chat_list_has_channels_direct_chats_and_overheard_ones(page):
    hub, msgs = page.ctl.lora, page.messages
    convs = hub.conversations()
    labels = {c["label"] for c in convs if c["kind"] == "channel"}
    assert {"# LongFast", "# Town", "# Public", "#wardrive"} <= labels      # a hashtag channel is not "# #..."
    heads = [msgs.convs.item(i).data(lora_header()) for i in range(msgs.convs.count())]
    assert "CHANNELS" in heads
    wardrive = conv_of(hub, "#wardrive")
    assert wardrive["preview"][0] == "Jo's Companion" and wardrive["network"] == "meshcore"
    # Finding a chat by what was said in it.
    msgs.find.setText("adverts an hour")
    rows = [msgs.convs.item(i).data(lora_conv()) for i in range(msgs.convs.count())]
    assert [r for r in rows if r] == [wardrive["id"]]
    msgs.find.setText("nothing like this")
    assert "No chat matches" in msgs.list_note.text()
    msgs.find.clear()
    # The LoRaPipe radio overhears the default channels of its presets: read only, not counted as new for you.
    drive(page.ctl, 120)
    heard = [c for c in hub.conversations() if c["kind"] == "heard"]
    assert heard and not heard[0]["can_send"] and "only listens" in heard[0]["why"]
    assert hub.unread_count() == sum(c["unread"] for c in hub.conversations() if c["kind"] != "heard")
    ok, why = hub.send(heard[0]["id"], "hello")
    assert not ok and "only listens" in why
    msgs.choose(heard[0]["id"])
    assert not msgs.entry.isEnabled() and "overheard by" in msgs.subtitle.text()


def lora_header():
    from qmdesk.loramessages import HEADER
    return HEADER


def lora_conv():
    from qmdesk.loramessages import CONV
    return CONV


def test_reading_a_chat_marks_it_read_and_messages_go_out_from_the_right_radio(page, app):
    hub, msgs = page.ctl.lora, page.messages
    wardrive = conv_of(hub, "#wardrive")
    hub.message_in(page.ctl.demo_lora.core, "channel", "1", "", "Jo's Companion", "Anyone at the meetup?", -101,
                   2.0, 1)
    assert hub.unread_count() >= 1
    msgs.choose(wardrive["id"])
    page.refresh()
    assert hub.unread.get(wardrive["id"], 0) == 0
    assert msgs.chat.messages[-1]["text"] == "Anyone at the meetup?"
    # A MeshCore channel message also carries "<your name>: ", so it has less room.
    assert msgs.counter.text() == "0/%d" % (lora.MC_TEXT_BYTES - len("QM Rover") - 2)
    msgs.entry.setText("x" * 200)
    assert not msgs.b_send.isEnabled() and "Too long" in msgs.note.text()
    msgs.entry.setText("On my way")
    assert msgs.send()
    page.ctl.demo_lora.core._later = [(0, *item[1:]) for item in page.ctl.demo_lora.core._later]
    page.ctl.demo_lora.step()
    page.refresh()
    assert msgs.chat.messages[-1]["dir"] == "out" and msgs.chat.messages[-1]["status"] == "heard"


def test_a_message_has_a_menu_to_copy_resend_and_answer_directly(page, app):
    hub, msgs = page.ctl.lora, page.messages
    longfast = conv_of(hub, "# LongFast")
    msgs.choose(longfast["id"])
    page.refresh()
    theirs = next(m for m in msgs.chat.messages if m["dir"] == "in" and m["from"])
    menu = msgs._menu(theirs, QPoint(0, 0))
    words = [a.text() for a in menu.actions()]
    assert "Copy text" in words and any(w.startswith("Message ") for w in words) and "Copy node id" in words
    next(a for a in menu.actions() if a.text() == "Copy text").trigger()
    assert QGuiApplication.clipboard().text() == theirs["text"]
    menu.close()
    # A message that did not get out can be sent again.
    assert msgs.send("Testing")
    mine = hub.thread(longfast["id"])[-1]
    hub.delivery(mine["id"], "failed", "no answer from the radio")
    page.refresh()
    menu = msgs._menu(msgs.chat.messages[-1], QPoint(0, 0))
    again = next(a for a in menu.actions() if a.text() == "Send again")
    again.trigger()
    assert hub.thread(longfast["id"])[-1]["status"] == "sending" and hub.thread(longfast["id"])[-1]["text"] == "Testing"
    menu.close()
    # Answer someone from a channel directly: a direct chat opens.
    menu = msgs._menu(theirs, QPoint(0, 0))
    next(a for a in menu.actions() if a.text().startswith("Message ")).trigger()
    assert msgs.current().endswith(":direct:" + theirs["from"])
    menu.close()
    # A direct chat can be deleted, after asking once on the button itself.
    direct = msgs.current()
    assert msgs.b_forget.isVisible()
    msgs.b_forget.click()
    assert msgs.b_forget.armed and direct in [c["id"] for c in hub.conversations()]
    msgs.b_forget.click()
    assert direct not in [c["id"] for c in hub.conversations()]


def test_you_sets_names_region_and_preset_on_each_radio(page, app):
    msgs = page.messages
    msgs.show_page(1)
    you = msgs.you
    mt = you.cards[page.ctl.demo_lora.radio.real]
    mc = you.cards[page.ctl.demo_lora.core.real]
    assert mt["long"].text() == "Quartermaster demo" and mt["short"].text() == "QMD"
    assert mc["long"].text() == "QM Rover" and "short" not in mc
    assert not mt["b_name"].isEnabled()                     # nothing changed yet
    mt["long"].setText("Kal on the road")
    mt["long"].textEdited.emit("Kal on the road")
    mt["short"].setText("KAL")
    mt["short"].textEdited.emit("KAL")
    assert mt["b_name"].isEnabled()
    you.refresh()                                           # what you typed is not put back while you type
    assert mt["long"].text() == "Kal on the road"
    assert you.save_name(mt)
    radio = page.ctl.demo_lora.radio
    assert (radio.name, radio.short) == ("Kal on the road", "KAL")
    mt["long"].setText("x" * 40)
    mt["long"].textEdited.emit("x" * 40)
    assert not mt["b_name"].isEnabled() and "Too long" in mt["name_note"].text()
    # MeshCore: a new name goes out with an advert, and "Announce me" sends one when you ask.
    core = page.ctl.demo_lora.core
    mc["long"].setText("Rover 2")
    mc["long"].textEdited.emit("Rover 2")
    assert you.save_name(mc) and core.name == "Rover 2" and core.adverts == 1
    mc["b_announce"].click()
    assert core.adverts == 2 and "Advert sent" in mc["name_note"].text()
    # Region and preset ask once, on the Apply button.
    mt["preset"].setCurrentIndex(mt["preset"].findData(4))
    mt["preset"].activated.emit(mt["preset"].currentIndex())
    mt["b_radio"].click()
    assert mt["b_radio"].armed and radio.lora["preset_code"] == 0
    mt["b_radio"].click()
    assert radio.lora["preset_code"] == 4 and radio.channels[0]["name"] == "MediumFast"
    eu = next(i for i in range(mc["preset"].count()) if (mc["preset"].itemData(i) or (0,))[0] == 869.618)
    mc["preset"].setCurrentIndex(eu)
    mc["preset"].activated.emit(eu)
    assert you.apply(mc) and core.radio["freq"] == 869.618
    you.refresh()
    assert mc["preset"].currentIndex() == eu


def test_channels_are_added_shared_and_removed_on_the_radio(page, app):
    hub, msgs = page.ctl.lora, page.messages
    msgs.show_page(2)
    panel = msgs.channels
    radio, core = page.ctl.demo_lora.radio, page.ctl.demo_lora.core
    mt, mc = panel.cards[radio.real], panel.cards[core.real]
    assert "default key" in mt["list"].text() and "private key, AES-128" in mt["list"].text()
    assert "hashtag channel" in mc["list"].text() and "public key" in mc["list"].text()
    # Meshtastic, with a new AES-256 key; its key is copied to share it.
    mt["name"].setText("Convoy")
    mt["how"].setCurrentIndex(mt["how"].findData("random32"))
    panel._typed(mt)
    assert mt["b_add"].isEnabled()
    assert panel.add(mt)
    slot = next(i for i, c in radio.channels.items() if c["name"] == "Convoy")
    assert len(radio.channels[slot]["key"]) == 32 and "AES-256" in mt["list"].text()
    panel._link(mt, "copy:%d" % slot)
    assert meshdecode.key_bytes(QGuiApplication.clipboard().text(), "meshtastic") == radio.channels[slot]["key"]
    assert any(c["label"] == "# Convoy" for c in hub.conversations())
    # A key you were given; a bad one is refused before anything is sent.
    mt["name"].setText("Club")
    mt["how"].setCurrentIndex(mt["how"].findData("paste"))
    mt["key"].setText("not a key")
    panel._typed(mt)
    assert not mt["b_add"].isEnabled()
    mt["key"].setText(meshdecode.key_text(bytes(range(16))))
    panel._typed(mt)
    assert panel.add(mt) and any(c["key"] == bytes(range(16)) for c in radio.channels.values())
    # Names longer than a Meshtastic channel may have are stopped.
    mt["name"].setText("A very long channel name")
    panel._typed(mt)
    assert not mt["b_add"].isEnabled() and "Too long" in mt["note"].text()
    # MeshCore #hashtag: the key comes from the name, so the decoder reads frames on it too.
    mc["name"].setText("meetup")
    mc["how"].setCurrentIndex(mc["how"].findData("hashtag"))
    panel._typed(mc)
    assert panel.add(mc)
    slot = next(i for i, c in core.channels.items() if c["name"] == "#meetup")
    assert core.channels[slot]["key"] == meshdecode.hashtag_secret("#meetup")
    assert any(k["name"] == "#meetup" for k in hub.keyring()["meshcore"])
    # Remove asks once, in the list itself; the primary channel has no Remove.
    assert "remove:0" not in mc["list"].text()
    panel._link(mc, "remove:%d" % slot)
    assert "Remove it from the radio?" in mc["list"].text() and slot in core.channels
    panel._link(mc, "no")
    assert slot in core.channels and "Remove it" not in mc["list"].text()
    panel._link(mc, "remove:%d" % slot)
    panel._link(mc, "yes:%d" % slot)
    assert slot not in core.channels
    # Chat opens the channel's conversation.
    panel._link(mt, "open:1")
    assert msgs.stack.currentIndex() == 0 and msgs.title.text() == "# Town"


def test_the_capture_tab_sets_where_to_listen_keys_and_exports(page, app, tmp_path):
    ctl, hub = page.ctl, page.ctl.lora
    page.tabs.setCurrentIndex(3)
    page.refresh()
    cap = page.capture
    assert cap.region.currentData() == "US" and "LoRaPipe on" in cap.now_text.text().replace("<b>", "")
    drive(ctl, 30)
    page.refresh()
    assert "frames" in cap.stats.text() and "meshtastic-US-LONG_FAST" in cap.survey.text()
    # Stay on one channel: the radio retunes, and the choice is kept for the next run.
    cap.mode.setCurrentIndex(cap.mode.findData("lock"))
    cap.channel.setCurrentIndex(cap.channel.findData("meshcore-US-NARROW"))
    assert hub.capture["mode"] == "lock" and hub.capture["channel"] == "meshcore-US-NARROW"
    assert ctl.prefs["lorapipe_mode"] == "lock" and ctl.prefs["lorapipe_channel"] == "meshcore-US-NARROW"
    plan, _ = hub.capture_plan()
    assert [c.id for c in plan] == ["meshcore-US-NARROW"]
    # Raw settings, as Kismet takes them.
    cap.custom.setText("906.875-250-11-5-2b")
    cap._custom()
    assert hub.capture["channel"] == "906.875-250-11-5-2b"
    cap.custom.setText("nonsense")
    cap._custom()
    assert cap.plan_note.text()
    # Keys: kept in the settings, never shown again, and removed with one click.
    cap.key_kind.setCurrentIndex(cap.key_kind.findData("meshtastic"))
    cap.key_name.setText("Secret")
    cap.key_text.setText("short")
    assert not cap.add_key() and cap.key_note.text()
    cap.key_text.setText(meshdecode.key_text(bytes(range(32))))
    assert cap.add_key() and ctl.prefs["lora_keys"][-1]["name"] == "Secret"
    assert any(k["name"] == "Secret" for k in hub.keyring()["meshtastic"])
    assert meshdecode.key_text(bytes(range(32))) not in cap.key_list.text()
    cap._forget_key("forget:%d" % (len(ctl.prefs["lora_keys"]) - 1))
    assert not any(k["name"] == "Secret" for k in hub.keyring()["meshtastic"])
    # Exports: nodes.csv, packets.csv and a KML.
    paths = cap.export()
    assert [p.name for p in paths] == ["nodes.csv", "packets.csv", "nodes.kml"]
    assert all(p.exists() and p.stat().st_size for p in paths)
    assert "Exported" in cap.files_text.text()


def test_the_page_says_what_is_saved_and_saves_now(page):
    hub = page.ctl.lora
    page.refresh()
    assert "for WDGWars and Wardrift" in page.saving.text() and page.b_save.isVisible()
    before = hub.status()["keeping"]
    assert before
    page.b_save.click()
    assert hub.status()["keeping"] == 0 and "last file" in page.saving.text() and not page.b_save.isVisible()
    assert list(hub.logs.glob("*.mesh.json.gz"))


@pytest.mark.linux_fonts
def test_every_lora_tab_fits_every_shape(app, tmp_path):
    from test_rotation import SIZES, overflow, window_with
    from PySide6.QtCore import QCoreApplication, QEvent
    from qmdesk import theme
    # Windows earlier tests left closed would all be styled again first, which takes minutes in a full run.
    from PySide6.QtWidgets import QMainWindow
    from qmdesk.widgets import Page
    for old in app.topLevelWidgets():
        if not old.isVisible() and isinstance(old, (QMainWindow, Page)):
            old.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.setStyleSheet(theme.STYLE)
    w = window_with(tmp_path, app)
    try:
        drive(w.ctl, 60)
        w.open_page("LoRa")
        page = w.pages["LoRa"]
        msgs = page.messages
        chat = next(c["id"] for c in w.ctl.lora.conversations() if c["count"])
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
            views = [(tab, None) for tab in (0, 1, 3, 4)] + [(2, "list"), (2, "chat"), (2, 1), (2, 2)]
            for tab, inner in views:
                page.tabs.setCurrentIndex(tab)
                if inner == "list":
                    msgs.show_page(0)
                    msgs.back()
                elif inner == "chat":
                    msgs.choose(chat)
                elif inner is not None:
                    msgs.show_page(inner)
                w.refresh()
                for _ in range(3):
                    app.processEvents()
                bad = overflow(page)
                assert not bad, (size, tab, inner, bad[:5])
                assert page.minimumSizeHint().width() <= page.width(), (size, tab, inner)
    finally:
        w.close()
        w.ctl.close()
        app.setStyleSheet("")


def test_packets_filter_and_open_in_the_inspector(page, app):
    hub = page.ctl.lora
    drive(page.ctl, 80)
    page.tabs.setCurrentIndex(1)
    page.refresh()
    total = page.packets.rowCount()
    assert total > 10 and page.packets.columnCount() == 7
    page.packet_network.setCurrentIndex(2)
    assert 0 < page.packets.rowCount() < total and all(p["network"] == "meshcore" for p in page.packet_rows)
    page.packet_network.setCurrentIndex(0)
    page.packet_show.setCurrentIndex(page.packet_show.findData("nodeinfo"))
    assert page.packet_rows and all(p["kind"] == "nodeinfo" for p in page.packet_rows)
    page.packet_show.setCurrentIndex(0)
    # A frame the LoRaPipe radio heard: where it came in, what the decoder read, and the bytes.
    row = next(i for i, p in enumerate(page.packet_rows) if p.get("raw"))
    page._packet_picked(row, 0)
    text = page.detail.text()
    assert "Heard on meshtastic-US-" in text and "sync 0x2b" in text and "bytes)" in text
    assert page.inspected is page.packet_rows[row]
    page.packet_find.setText(page.inspected.get("name") or page.inspected["node"])
    assert page.packet_rows and len(page.packet_rows) < total
    page.packet_find.clear()
    # A node's details: telemetry, what it hears and who it passed packets on for.
    page.tabs.setCurrentIndex(0)
    node = next(r for r in hub.rows() if r["live"])
    page.select(node["key"])
    assert display_words(node["name"] or node["short"]) in page.detail.text()


def display_words(name):
    return name.replace("&", "&amp;").replace("<", "&lt;").replace("'", "'")
