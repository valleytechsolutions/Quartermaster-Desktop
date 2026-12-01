"""LoRa messaging and radio settings, the sticks meshtasticd runs, and why a port is or is not a radio."""

import json
import os
import stat
import struct
import subprocess
import time

import pytest

from quartermaster import hardware

from qmdesk import lora
from test_lora import (FakePort, HOME, OWN, SOURCE, fix, from_radio, meshcore_device, meshtastic_device, packet,
                       pb, pf, plug, pv, refuse, user)


def to_radio_frames(port):
    """Every ToRadio the radio was sent, as {field: (wire, value)}."""
    out = []
    for data in port.written:
        rest = data[len(lora.WAKE):] if data.startswith(lora.WAKE) else data
        out += [lora._pb(frame) for frame in lora.Deframer(lora.MESHTASTIC).feed(rest)]
    return out


def ready(radio, steps=10):
    for _ in range(steps):
        radio.step()


@pytest.fixture
def hub(tmp_path):
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, tcp_factory=refuse, sys_usb=tmp_path / "no-usb",
                   sys_tty=tmp_path / "no-tty", messages_path=tmp_path / "cfg" / "lora-messages.json")
    yield hub
    for radio in list(hub.radios.values()):
        radio.stop()


def routing(request_id, error=0, source=OWN):
    data = pv(1, lora.ROUTING_PORT) + pb(2, pv(3, error)) + pf(6, "<I", request_id)
    body = pf(1, "<I", source) + pf(2, "<I", OWN) + pb(4, data)
    return from_radio(pb(2, body))


def test_meshtastic_channels_and_a_message_out_and_back(hub):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    ready(radio)
    channels = {c["index"]: c["name"] for c in radio.channel_list()}
    assert channels == {0: "LongFast", 1: "Town"}          # the default channel takes its preset's name
    # Transmit is off in this radio's settings: nothing can be sent until it is turned on.
    convs = hub.conversations()
    assert [c["label"] for c in convs] == ["# LongFast", "# Town"]
    ok, why = hub.send(convs[0]["id"], "hello mesh")
    assert not ok and "Transmit is off" in why and not hub.messages
    assert all(1 not in f for f in to_radio_frames(port))   # nothing went on the air
    radio.lora["transmit"] = True
    port.written.clear()
    ok, why = hub.send(convs[1]["id"], "hello town")
    assert ok, why
    radio.step()
    sent = [f for f in to_radio_frames(port) if 1 in f]
    assert len(sent) == 1
    body = lora._pb(sent[0][1][1])
    data = lora._pb(lora._raw(body, 4))
    assert lora._fixed(body, 2, "<I") == lora.BROADCAST and lora._uint(body, 3) == 1
    assert lora._uint(data, 1) == lora.TEXT_PORT and lora._raw(data, 2) == b"hello town"
    assert lora._uint(body, 10) == 1 and lora._uint(body, 9) == 3          # an ack wanted, the radio's hop limit
    pid = lora._fixed(body, 6, "<I")
    message = hub.thread(convs[1]["id"])[-1]
    assert message["dir"] == "out" and message["status"] == "sending"
    # Another node passing it on is the radio's ack for a channel message.
    port.feed(routing(pid))
    ready(radio, 3)
    assert hub.thread(convs[1]["id"])[-1]["status"] == "heard"
    # A message for you, and one on a channel.
    dm = pf(1, "<I", SOURCE) + pf(2, "<I", OWN) + pb(4, pv(1, 1) + pb(2, b"just you")) + pf(6, "<I", 5) + \
        pv(12, -90) + pf(8, "<f", 4.0)
    port.feed(from_radio(pb(2, dm)))
    port.feed(from_radio(packet(4, user(SOURCE, "Sam's T-Echo", "SAM"))))
    port.feed(from_radio(packet(1, b"on the channel", rssi=-104)))
    ready(radio, 5)
    direct = hub.conv_id(radio, "direct", "%08x" % SOURCE)
    assert [m["text"] for m in hub.thread(direct)] == ["just you"]
    assert hub.thread(direct)[0]["rssi"] == -90
    channel = hub.thread(convs[0]["id"])[-1]
    assert channel["text"] == "on the channel" and channel["name"] == "Sam's T-Echo" and channel["hops"] == 1
    assert hub.status()["unread"] == 2
    labels = [c["label"] for c in hub.conversations()]
    assert "@ Sam's T-Echo" in labels
    hub.mark_read(direct)
    assert hub.status()["unread"] == 1
    # The packet log keeps only that a text was sent, never what it said.
    assert "on the channel" not in json.dumps(hub.recent())


def test_a_direct_message_is_delivered_only_when_its_node_acks(hub):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    ready(radio)
    radio.lora["transmit"] = True
    conv, why = hub.open_direct("meshtastic", "55667788")
    assert conv and why is None and hub.conversations()[-1]["label"] == "@ Hilltop"
    assert hub.send(conv, "ping")[0]
    radio.step()
    pid = lora._fixed(lora._pb([f for f in to_radio_frames(port) if 1 in f][-1][1][1]), 6, "<I")
    port.feed(routing(pid, source=OWN))                     # a relay heard it go: not delivered yet
    ready(radio, 2)
    assert hub.thread(conv)[-1]["status"] == "relayed"
    port.feed(routing(pid, source=0x55667788))
    ready(radio, 2)
    assert hub.thread(conv)[-1]["status"] == "delivered"
    # A refusal says why.
    assert hub.send(conv, "again")[0]
    radio.step()
    pid = lora._fixed(lora._pb([f for f in to_radio_frames(port) if 1 in f][-1][1][1]), 6, "<I")
    port.feed(routing(pid, error=5))
    ready(radio, 2)
    last = hub.thread(conv)[-1]
    assert last["status"] == "failed" and last["detail"] == "no one answered"
    # Too long is refused before anything is sent.
    ok, why = hub.send(conv, "x" * 201)
    assert not ok and "201 of 200" in why


def test_meshtastic_preset_change_keeps_every_other_setting(hub):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    ready(radio)
    port.written.clear()
    ok, why = hub.apply(radio.real, preset=9, transmit=True)
    assert ok, why
    radio.step()
    frames = [f for f in to_radio_frames(port) if 1 in f]
    assert len(frames) == 1
    body = lora._pb(frames[0][1][1])
    assert lora._fixed(body, 2, "<I") == OWN                  # to the radio itself
    data = lora._pb(lora._raw(body, 4))
    assert lora._uint(data, 1) == lora.ADMIN_PORT
    admin = lora._pb(lora._raw(data, 2))
    config = lora._pb(lora._raw(admin, 34))
    cfg = lora._pb(lora._raw(config, 6))
    assert lora._uint(cfg, 2) == 9 and lora._uint(cfg, 1) == 1 and lora._uint(cfg, 9) == 1
    assert lora._uint(cfg, 7) == 1 and lora._uint(cfg, 8) == 3   # region and hop limit as they were
    # It reads the settings back a moment later.
    radio._refresh_at = 0
    port.written.clear()
    radio.step()
    assert any(3 in f for f in to_radio_frames(port))
    assert not hub.apply(radio.real, preset=99)[0]
    assert not hub.apply("/dev/none", preset=0)[0]


def mc_frame(body):
    return b">" + struct.pack("<H", len(body)) + body


def companion(sent):
    """A MeshCore companion radio that answers as MyMesh.cpp does, and keeps what it was sent."""
    def reply(data):
        out = meshcore_device(data)
        if not data.startswith(b"<"):
            return out
        frame = data[3:3 + struct.unpack("<H", data[1:3])[0]]
        sent.append(frame)
        code = frame[0]
        if code == lora.MC_DEVICE_QUERY:
            body = bytes([lora.MC_DEVICE_INFO, 9, 50, 2]) + bytes(4) + b"1 Nov 2026\0\0" + \
                b"Heltec V3".ljust(40, b"\0") + b"v1.9.1".ljust(20, b"\0") + bytes([1, 0])
            out += mc_frame(body)
        elif code == lora.MC_GET_CHANNEL:
            if frame[1] == 0:
                out += mc_frame(bytes([lora.MC_CHANNEL_INFO, 0]) + b"Public".ljust(32, b"\0") + b"\x8b" * 16)
            else:
                out += mc_frame(bytes([lora.MC_ERR, 2]))
        elif code == lora.MC_GET_CONTACTS:
            contact = bytes([lora.MC_CONTACT]) + bytes([5]) * 32 + bytes([1, 0, 0xFF]) + bytes(64) + \
                b"Jo".ljust(32, b"\0") + struct.pack("<Iii", int(time.time()) - 60, 0, 0)
            out += mc_frame(bytes([lora.MC_CONTACTS_START, 1, 0, 0, 0])) + mc_frame(contact) + \
                mc_frame(bytes([lora.MC_END_CONTACTS, 0, 0, 0, 0]))
        elif code == lora.MC_SYNC_NEXT:
            if not companion.queue.get(id(sent)):
                out += mc_frame(bytes([lora.MC_NO_MORE]))
            else:
                out += mc_frame(companion.queue[id(sent)].pop(0))
        elif code == lora.MC_SEND_CHANNEL_TXT:
            out += mc_frame(bytes([lora.MC_OK]))
        elif code == lora.MC_SEND_TXT:
            out += mc_frame(bytes([lora.MC_SENT, 0]) + struct.pack("<II", 0xA1B2C3D4, 4000))
        elif code == lora.MC_SET_RADIO:
            out += mc_frame(bytes([lora.MC_OK]))
        return out
    return reply


companion.queue = {}


def plug_meshcore(hub, port, real="/dev/ttyACM3"):
    hub.factory = lambda *a, **k: port
    original = lora.MeshtasticRadio.probe
    lora.MeshtasticRadio.probe = staticmethod(lambda p: original(p, wait=0.2))
    try:
        assert hub.probe(real, real)
    finally:
        lora.MeshtasticRadio.probe = original
        hardware.forget_ports([real])
    return hub.radios[real]


def test_meshcore_channels_contacts_and_messages(hub):
    sent = []
    port = FakePort(companion(sent))
    radio = plug_meshcore(hub, port)
    ready(radio, 30)
    assert radio.model == "Heltec V3" and radio.max_channels == 2 and radio.repeat == 1
    assert {c["index"]: c["name"] for c in radio.channel_list()} == {0: "Public"}
    assert "050505050505" in radio.contacts
    # Only asking commands so far: nothing went on the air.
    assert {f[0] for f in sent} <= lora.MC_SAFE
    # A message waits on the radio: it is fetched, with its signal (protocol v3).
    channel_msg = bytes([lora.MC_CHANNEL_MSG3, 26 & 0xFF, 0, 0, 0, 2, 0]) + struct.pack("<I", int(time.time())) + \
        b"Ridge: anyone out tonight?"
    direct_msg = bytes([lora.MC_CONTACT_MSG3, 40, 0, 0]) + bytes([5]) * 6 + bytes([0xFF, 0]) + \
        struct.pack("<I", int(time.time())) + b"hi from Jo"
    companion.queue[id(sent)] = [channel_msg, direct_msg]
    port.feed(mc_frame(bytes([lora.MC_PUSH_WAITING])))
    ready(radio, 30)
    public = hub.conv_id(radio, "channel", 0)
    msg = hub.thread(public)[-1]
    assert msg["text"] == "anyone out tonight?" and msg["name"] == "Ridge" and msg["snr"] == 6.5 and msg["hops"] == 2
    jo = hub.conv_id(radio, "direct", "050505050505")
    msg = hub.thread(jo)[-1]
    assert msg["text"] == "hi from Jo" and msg["name"] == "Jo" and msg["snr"] == 10.0 and msg["hops"] is None
    # Sending on the channel: the radio's OK is all MeshCore says.
    assert hub.send(public, "on my way")[0]
    ready(radio, 10)
    assert hub.thread(public)[-1]["status"] == "sent"
    out = [f for f in sent if f[0] == lora.MC_SEND_CHANNEL_TXT][-1]
    assert out[1] == 0 and out[2] == 0 and out[7:] == b"on my way"
    # A direct message is delivered when the radio says the other end acked it.
    assert hub.send(jo, "see you")[0]
    ready(radio, 10)
    out = [f for f in sent if f[0] == lora.MC_SEND_TXT][-1]
    assert out[7:13] == bytes([5]) * 6 and out[13:] == b"see you"
    assert hub.thread(jo)[-1]["status"] == "sent"
    port.feed(mc_frame(bytes([lora.MC_PUSH_CONFIRMED]) + struct.pack("<II", 0xA1B2C3D4, 2300)))
    ready(radio, 3)
    last = hub.thread(jo)[-1]
    assert last["status"] == "delivered" and "2.3 s" in last["detail"]
    # Only contacts can be messaged, and a channel message has room for "<name>: " too.
    ok, why = hub.send(hub.conv_id(radio, "direct", "0a0b0c0d0e0f"), "hello")
    assert not ok and "contacts" in why
    assert radio.text_room("channel") == lora.MC_TEXT_BYTES - len("Pocket") - 2
    # New radio settings, keeping its repeat setting.
    ok, why = hub.apply(radio.real, freq=869.618, bw=62.5, sf=8, cr=8)
    assert ok, why
    ready(radio, 10)
    out = [f for f in sent if f[0] == lora.MC_SET_RADIO][-1]
    assert struct.unpack("<II", out[1:9]) == (869618, 62500) and tuple(out[9:]) == (8, 8, 1)
    assert radio.notice == "Radio settings saved."
    assert not hub.apply(radio.real, sf=13)[0]
    # Every command sent was an asking one, or one of yours.
    assert {f[0] for f in sent} <= lora.MC_SAFE | lora.MC_YOURS


def test_messages_are_kept_for_you_only_and_never_in_the_packet_log(hub, tmp_path):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    ready(radio)
    radio.lora["transmit"] = True
    conv = hub.conversations()[0]["id"]
    assert hub.send(conv, "kept")[0]
    hub.save_messages(force=True)
    path = tmp_path / "cfg" / "lora-messages.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    data = json.loads(path.read_text())
    assert data["messages"][0]["text"] == "kept"
    again = lora.Hub(tmp_path / "logs2", threads=False, messages_path=path, tcp_factory=refuse)
    kept = again.thread(conv)
    assert kept[0]["text"] == "kept" and kept[0]["status"] == "unconfirmed"     # the app closed before an answer
    assert again.conversations()[0]["live"] is False
    again.clear_messages()
    assert not json.loads(path.read_text())["messages"]


def sysfs_stick(root, product, serial="0001"):
    node = root / "1-2"
    node.mkdir(parents=True)
    (node / "idVendor").write_text("1a86\n")
    (node / "idProduct").write_text("5512\n")
    (node / "product").write_text(product + "\n")
    (node / "serial").write_text(serial + "\n")
    other = root / "1-3"
    other.mkdir()
    (other / "idVendor").write_text("0bda\n")
    (other / "idProduct").write_text("2838\n")
    return root


def test_usb_to_spi_sticks_are_found_by_name(tmp_path):
    sticks = lora.spi_sticks(sysfs_stick(tmp_path / "a", "MESHSTICK 1262"))
    assert sticks == [{"usb_id": "1a86:5512", "product": "MESHSTICK 1262", "label": "Elecrow MeshStick",
                       "config": "lora-usb-meshstick-1262.yaml", "serial": "0001", "known": True}]
    toad = lora.spi_sticks(sysfs_stick(tmp_path / "b", "MESHTOAD"))[0]
    assert toad["label"] == "MeshToad" and toad["config"] == "lora-usb-meshtoad-e22.yaml"
    plain = lora.spi_sticks(sysfs_stick(tmp_path / "c", "USB2.0-Ser!"))[0]
    assert not plain["known"] and plain["config"] == ""
    assert lora.spi_sticks(tmp_path / "missing") == []


def test_a_stick_is_heard_through_meshtasticd(tmp_path):
    usb = sysfs_stick(tmp_path / "usb", "MESHSTICK 1262")
    ports = []

    def connect(host, port):
        assert (host, port) == ("127.0.0.1", 4403)
        ports.append(FakePort(meshtastic_device))
        return ports[-1]
    changes = []
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, sys_usb=usb, tcp_factory=connect,
                   on_change=lambda kind, name: changes.append((kind, name)))
    hub.scan_daemons()
    assert ("stick", "Elecrow MeshStick") in changes
    radio = hub.radios["tcp:127.0.0.1:4403"]
    assert radio.networked and radio.info()["port"] == "127.0.0.1:4403"
    assert radio.label == "Heltec V3"                # the radio's own word wins when it has one
    assert hub.status()["sticks"][0]["label"] == "Elecrow MeshStick"
    hub.scan_daemons()
    assert len(ports) == 1                           # connected once
    radio.stop()
    hub.lost(radio)
    assert "tcp:127.0.0.1:4403" not in hub.radios
    assert hardware.port_holder("tcp:127.0.0.1:4403") is None


def test_meshtasticd_taken_by_another_app_is_not_fought_over(tmp_path, monkeypatch):
    """meshtasticd serves one app at a time: each quick drop waits longer before connecting again."""
    usb = sysfs_stick(tmp_path / "usb", "GLYTCH Mesh Mod")
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, sys_usb=usb,
                   tcp_factory=lambda host, port: FakePort(meshtastic_device))
    assert lora.spi_sticks(usb)[0]["label"] == "Glytch Mesh Mod"
    clock = [1000.0]
    monkeypatch.setattr(lora.time, "monotonic", lambda: clock[0])
    waits = []
    for _ in range(7):
        hub.scan_daemons(force=True)
        radio = hub.radios["tcp:127.0.0.1:4403"]
        radio.state = lora.GONE                        # meshtasticd closed it at once
        radio.stop()
        hub.lost(radio)
        waits.append(hub._host_tries["tcp:127.0.0.1:4403"] - clock[0])
        hub.scan_daemons()
        assert "tcp:127.0.0.1:4403" not in hub.radios   # not again until the wait is over
    assert waits == [6.0, 12.0, 24.0, 48.0, 96.0, 120.0, 120.0]
    assert "one app at a time" in hub.status()["host_errors"]["127.0.0.1:4403"]
    # A connection that lasted starts the count again.
    hub.scan_daemons(force=True)
    radio = hub.radios["tcp:127.0.0.1:4403"]
    assert "127.0.0.1:4403" not in hub.status()["host_errors"]
    radio.opened -= lora.DROP_RESET_SECONDS
    radio.stop()
    hub.lost(radio)
    assert hub._host_tries["tcp:127.0.0.1:4403"] - clock[0] == 6.0


def test_lora_udev_rules_are_sound():
    assets = lora.Path(lora.__file__).parent / "assets"
    rules = (assets / "71-quartermaster-lora.rules").read_text()
    for vid in lora.LORA_VIDS:
        assert 'ATTRS{idVendor}=="%s", ENV{ID_MM_DEVICE_IGNORE}="1"' % vid in rules
    assert rules.count('GOTO="qm_lora_end"') == 2 and 'LABEL="qm_lora_end"' in rules
    start = (assets / "99-quartermaster-meshtasticd.rules").read_text()
    assert 'ATTR{idVendor}=="1a86", ATTR{idProduct}=="5512"' in start and "reset-failed meshtasticd" in start
    assert "99-quartermaster-meshtasticd.rules" in (assets / "meshtasticd-setup.sh").read_text()


def test_other_meshtasticd_hosts(tmp_path):
    tried = []

    def connect(host, port):
        tried.append((host, port))
        raise OSError(113, "No route to host")
    hub = lora.Hub(tmp_path / "logs", threads=False, sys_usb=tmp_path / "none", tcp_factory=connect)
    assert hub.add_host("172.16.52.1") == "172.16.52.1:4403"
    assert hub.add_host("pager.local:4404") == "pager.local:4404"
    assert hub.add_host("bad host") is None and hub.add_host("x:99999") is None
    hub.scan_daemons(force=True)
    assert ("172.16.52.1", 4403) in tried and ("pager.local", 4404) in tried
    assert hub.status()["host_errors"]["172.16.52.1:4403"].startswith("not answering")
    hub.remove_host("172.16.52.1:4403")
    assert hub.hosts == ["pager.local:4404"]


def test_each_port_says_why_it_is_or_is_not_a_radio(hub, tmp_path, monkeypatch):
    root = tmp_path / "sys"
    sys_tty, dev = root / "tty", root / "dev"
    dev.mkdir(parents=True)
    for name, vid, pid in (("ttyUSB0", "10c4", "ea60"), ("ttyUSB1", "0403", "6001")):
        usb = root / "usb" / name
        (usb / "if").mkdir(parents=True)
        (usb / "idVendor").write_text(vid)
        (usb / "idProduct").write_text(pid)
        (sys_tty / name).mkdir(parents=True)
        os.symlink(usb / "if", sys_tty / name / "device")
        (dev / name).write_text("")
    hub.sys_tty, hub.dev, hub.by_id = sys_tty, dev, root / "none"

    def denied(*a, **k):
        raise PermissionError(13, "Permission denied")
    hub.factory = denied
    hub.scan()
    words = {r["port"]: r for r in hub.status()["ports"]}
    assert words["ttyUSB0"]["state"] == "wait" and "Just plugged in" in words["ttyUSB0"]["words"]
    assert words["ttyUSB1"]["state"] == "other"
    for real in list(hub._seen):
        hub._seen[real] -= lora.SETTLE_SECONDS + 1
    hub.scan()
    words = {r["port"]: r for r in hub.status()["ports"]}
    assert words["ttyUSB0"]["state"] == "error" and "dialout" in words["ttyUSB0"]["words"]
    # A port of another maker is asked when you ask for it.
    asked = []
    monkeypatch.setattr(hub, "probe", lambda path, real, product="": asked.append(real) or False)
    hub.ask_port(os.path.realpath(dev / "ttyUSB1"))
    hub.scan()
    assert asked == [os.path.realpath(dev / "ttyUSB1")]
    words = {r["port"]: r for r in hub.status()["ports"]}
    assert words["ttyUSB1"]["state"] == "none"


def test_meshtasticd_setup_script_is_sound():
    script = lora.Path(lora.__file__).parent / "assets" / "meshtasticd-setup.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    text = script.read_text()
    assert "network:/Meshtastic:/beta" in text and "ppa:meshtastic/beta" in text
    # A config name that could reach outside meshtasticd's folder is refused before anything is done.
    done = subprocess.run(["bash", str(script), "../../etc/passwd"], capture_output=True, text=True)
    assert done.returncode != 0


def test_routing_and_text_parse_from_wire_bytes():
    text = pf(1, "<I", SOURCE) + pf(2, "<I", OWN) + pv(3, 2) + pb(4, pv(1, 1) + pb(2, "héllo\x00".encode()))
    assert lora.meshtastic_inbound(text)[:5] == ("text", SOURCE, OWN, 2, "héllo")
    assert lora.meshtastic_inbound(pf(1, "<I", SOURCE) + pb(4, pv(1, 3) + pb(2, b"x"))) is None
    items = lora._items(pv(1, 1) + pv(2, 0) + pf(103, "<I", 7) + pf(103, "<I", 8) + pb(5, b"ab"))
    assert [n for n, _ in items] == [1, 2, 103, 103, 5]
    with pytest.raises(ValueError):
        lora._items(b"\x0a\x05ab")
    assert HOME
