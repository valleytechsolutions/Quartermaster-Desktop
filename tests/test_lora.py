"""LoRa radios on USB: Meshtastic and MeshCore found by themselves, listened to without transmitting, and logged."""

import gzip
import json
import struct
import time

import pytest

from quartermaster import hardware, mesh

from qmdesk import lora


# A tiny protobuf writer, to build what a Meshtastic radio sends.
def varint(value):
    if value < 0:
        value += 1 << 64
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def pv(n, value):
    return varint(n << 3) + varint(value)


def pb(n, data):
    return varint(n << 3 | 2) + varint(len(data)) + data


def pf(n, fmt, value):
    return varint(n << 3 | 5) + struct.pack(fmt, value)


HOME = (39.9612, -82.9988)
OWN = 0x0A0B0C0D
SOURCE = 0x1234ABCD


def position(lat, lon):
    return pf(1, "<i", int(lat * 1e7)) + pf(2, "<i", int(lon * 1e7)) + pv(3, 240)


def user(num, name, short, role=2, hw=43):
    return pb(1, b"!%08x" % num) + pb(2, name.encode()) + pb(3, short.encode()) + pv(5, hw) + pv(7, role)


def packet(port, payload, source=SOURCE, rssi=-97, snr=6.25, hop_start=3, hop_limit=2, mqtt=False, dest=0xFFFFFFFF):
    data = pv(1, port) + pb(2, payload)
    body = pf(1, "<I", source) + pf(2, "<I", dest) + pv(3, 0) + pb(4, data) + pf(6, "<I", 77) + \
        pf(8, "<f", snr) + pv(9, hop_limit) + pv(12, rssi) + pv(15, hop_start)
    if mqtt:
        body += pv(14, 1)
    return pb(2, body)


def from_radio(inner):
    return lora.frame_meshtastic(pv(1, 1) + inner)


def config_reply(nonce):
    lora_cfg = pv(1, 1) + pv(2, 0) + pv(7, 1) + pv(8, 3)       # preset, LongFast, US, 3 hops, transmit off
    node = pv(1, 0x55667788) + pb(2, user(0x55667788, "Hilltop", "HILL")) + \
        pb(3, position(HOME[0] + 0.01, HOME[1])) + pf(5, "<I", int(time.time()) - 600) + pf(4, "<f", 4.5) + pv(9, 1)
    me = pv(1, OWN) + pb(2, user(OWN, "My Heltec", "ME", role=0, hw=43))
    primary = pv(1, 0) + pb(2, pb(2, b"\x01")) + pv(3, 1)                 # the default channel: no name
    town = pv(1, 1) + pb(2, pb(2, bytes(16)) + pb(3, b"Town")) + pv(3, 2)
    off = pv(1, 2) + pv(3, 0)
    return (from_radio(pb(3, pv(1, OWN))) + from_radio(pb(13, pb(1, b"2.5.6.abc"))) +
            from_radio(pb(5, pb(6, lora_cfg))) + from_radio(pb(10, primary)) + from_radio(pb(10, town)) +
            from_radio(pb(10, off)) + from_radio(pb(4, me)) + from_radio(pb(4, node)) + from_radio(pv(7, nonce)))


class FakePort:
    """A serial port with a radio on the other end: reply(written bytes) gives what it answers."""

    def __init__(self, reply=None):
        self.reply = reply or (lambda data: b"")
        self.written = []
        self.queue = bytearray()
        self.closed = False

    def write(self, data):
        self.written.append(bytes(data))
        self.queue += self.reply(bytes(data))
        return len(data)

    def feed(self, data):
        self.queue += data

    @property
    def in_waiting(self):
        return len(self.queue)

    def read(self, size=1):
        if self.closed:
            raise OSError("closed")
        if not self.queue:
            time.sleep(0.002)
            return b""
        out = bytes(self.queue[:size])
        del self.queue[:size]
        return out

    def reset_input_buffer(self):
        self.queue.clear()

    def close(self):
        self.closed = True


def meshtastic_device(data):
    if data.startswith(lora.WAKE):
        frames = lora.Deframer(lora.MESHTASTIC).feed(data[len(lora.WAKE):])
        for frame in frames:
            f = lora._pb(frame)
            if 3 in f:
                return config_reply(f[3][1])
    return b""


def fix():
    return {"valid": True, "latitude": HOME[0], "longitude": HOME[1], "hdop": 0.9, "age_seconds": 0.1}


def refuse(host, port):
    raise ConnectionRefusedError(111, "Connection refused")


@pytest.fixture
def hub(tmp_path):
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, tcp_factory=refuse, sys_usb=tmp_path / "no-usb",
                   sys_tty=tmp_path / "no-tty")
    yield hub
    for radio in list(hub.radios.values()):
        radio.stop()


def plug(hub, port, real="/dev/ttyACM7"):
    hub.factory = lambda *a, **k: port
    try:
        assert hub.probe(real, real, "CP2102")
        return hub.radios[real]
    finally:
        hardware.forget_ports([real])


def test_deframer_skips_boot_noise_and_finds_frames():
    d = lora.Deframer(lora.MESHTASTIC)
    stream = b"INFO | boot \x94 junk\r\n" + lora.frame_meshtastic(b"abc") + b"\x94\xc3\xff\xffxx" + \
        lora.frame_meshtastic(b"de")
    out = []
    for i in range(0, len(stream), 5):
        out += d.feed(stream[i:i + 5])
    assert out == [b"abc", b"de"]
    m = lora.Deframer(lora.MESHCORE)
    assert m.feed(b"noise>\x02\x00hi>\x01") == [b"hi"]
    assert m.feed(b"\x00z") == [b"z"]


def test_meshtastic_radio_is_found_and_its_node_list_kept_apart(hub):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    assert isinstance(radio, lora.MeshtasticRadio)
    info = radio.info()
    assert info["own"] == "%08x" % OWN and info["settings"] == "US · LongFast" and info["transmit"] is False
    assert info["firmware"] == "2.5.6.abc" and radio.label == "Heltec V3" and radio.name == "My Heltec"
    rows = {row["id"]: row for row in hub.rows()}
    assert set(rows) == {"55667788"}             # its own node is not a node it heard
    known = rows["55667788"]
    assert not known["live"] and known["name"] == "Hilltop" and known["role"] == "ROUTER"
    assert known["position"][0] == pytest.approx(HOME[0] + 0.01)
    assert hub.status()["packets"] == 0 and hub.segment is None   # nothing heard, nothing logged


def test_meshtastic_packets_are_heard_mapped_and_logged(hub, tmp_path):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    port.feed(from_radio(packet(4, user(SOURCE, "Sam's T-Echo", "SAM", role=0, hw=7))))
    port.feed(from_radio(packet(3, position(HOME[0] + 0.002, HOME[1] + 0.003), rssi=-88)))
    port.feed(from_radio(packet(1, b"hello there", rssi=-101, snr=-3.5)))
    port.feed(from_radio(packet(67, pb(2, pv(1, 87) + pf(2, "<f", 3.98)))))
    port.feed(from_radio(packet(1, b"from the internet", mqtt=True)))
    port.feed(from_radio(packet(1, b"mine", source=OWN)))
    for _ in range(20):
        radio.step()
    node = hub.node(("meshtastic", "%08x" % SOURCE))
    assert node["live"] and node["name"] == "Sam's T-Echo" and node["short"] == "SAM" and node["hw"] == "LILYGO T-Echo"
    assert node["packets"] == 4 and node["kinds"] == {"nodeinfo": 1, "position": 1, "text": 1, "telemetry": 1}
    assert node["best_rssi"] == -88 and node["hops"] == 1 and node["battery"] == 87 and node["voltage"] == 3.98
    assert node["position"][:2] == (pytest.approx(HOME[0] + 0.002), pytest.approx(HOME[1] + 0.003))
    assert node["heard"] and node["heard"][0][:2] == HOME
    assert hub.mqtt == 1 and hub.total == 4
    texts = [p for p in hub.recent() if p["kind"] == "text"]
    assert texts and "hello" not in json.dumps(texts) and texts[0]["length"] == 11
    done = hub.close_segment()
    names = sorted(p.name for p in done)
    assert names[0].endswith(".lora.jsonl") and names[1].endswith(".mesh.json.gz")
    data = mesh.load(next(p for p in done if mesh.is_mesh(p)))
    assert data["format"] == "quartermaster-mesh-1" and len(data["nodes"]) == 1
    entry = data["nodes"][0]
    assert entry["node_id"] == "%08x" % SOURCE and entry["name"] == "Sam's T-Echo" and entry["heard"] == 4
    assert entry["reported"]["lat"] == pytest.approx(HOME[0] + 0.002)
    assert mesh.wdgwars_records(data)[0]["node_id"] == "%08x" % SOURCE
    assert mesh.wardrift_nodes(data, time.time())[0]["node_type"] == "COMPANION"
    log = next(p for p in done if p.name.endswith(".lora.jsonl"))
    header = json.loads(log.read_text().splitlines()[0])
    assert header["rec"] == "header" and header["format"] == lora.FORMAT and header["radios"][0]["kind"] == "meshtastic"
    rows = lora.read_packets(log)
    assert len(rows) == 4 and rows[1]["node_lat"] == pytest.approx(HOME[0] + 0.002) and rows[0]["lat"] == HOME[0]
    assert not list((tmp_path / "logs").glob(".qmdesk-lora_*"))


def test_quartermaster_only_asks_a_meshtastic_radio_and_never_sends_a_packet(hub):
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    radio._beat = 0
    radio.step()
    for data in port.written:
        rest = data[len(lora.WAKE):] if data.startswith(lora.WAKE) else data
        for frame in lora.Deframer(lora.MESHTASTIC).feed(rest):
            # ToRadio: want_config_id (3) or heartbeat (7) only. A packet (1) would go on the air.
            assert set(lora._pb(frame)) <= {3, 7}
    assert any(data == lora.HEARTBEAT for data in port.written)


def test_a_port_that_is_not_a_radio_is_let_go(hub, monkeypatch):
    monkeypatch.setattr(lora.MeshtasticRadio, "probe", staticmethod(lambda port: None))
    monkeypatch.setattr(lora.MeshCoreRadio, "probe", staticmethod(lambda port: None))
    port = FakePort()
    hub.factory = lambda *a, **k: port
    assert not hub.probe("/dev/ttyUSB5", "/dev/ttyUSB5")
    assert port.closed and hardware.port_holder("/dev/ttyUSB5") is None and not hub.radios


def advert(seed, name, lat, lon, role=2):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.from_private_bytes(bytes([seed]) * 32)
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    stamp = struct.pack("<I", int(time.time()))
    app = bytes([0x10 | 0x80 | role]) + struct.pack("<ii", int(lat * 1e6), int(lon * 1e6)) + name.encode()
    signature = key.sign(public + stamp + app)
    raw = bytes([(4 << 2) | 1, 2]) + b"\xaa\xbb" + public + stamp + signature + app
    return public, raw


def meshcore_device(data):
    out = b""
    for frame in [data[3:3 + struct.unpack("<H", data[1:3])[0]]] if data.startswith(b"<") else []:
        if frame[0] == lora.MC_APP_START:
            body = bytes([lora.MC_SELF_INFO, 1, 22, 22]) + bytes([9]) * 32 + struct.pack("<ii", 0, 0) + bytes(4) + \
                struct.pack("<II", 910525, 62500) + bytes([7, 5]) + b"Pocket"
            out += b">" + struct.pack("<H", len(body)) + body
    return out


def test_meshcore_companion_is_found_and_its_signed_adverts_heard(hub):
    port = FakePort(meshcore_device)
    hub.factory = lambda *a, **k: port
    real = "/dev/ttyACM3"
    # Not a Meshtastic radio: the Meshtastic ask times out quickly in this test.
    original = lora.MeshtasticRadio.probe
    lora.MeshtasticRadio.probe = staticmethod(lambda p: original(p, wait=0.2))
    try:
        assert hub.probe(real, real)
    finally:
        lora.MeshtasticRadio.probe = original
        hardware.forget_ports([real])
    radio = hub.radios[real]
    assert isinstance(radio, lora.MeshCoreRadio)
    assert radio.name == "Pocket" and radio.settings == "910.525 MHz · 62.5 kHz · SF7 · CR4/5"
    public, raw = advert(3, "Ridge Rpt", HOME[0] - 0.01, HOME[1] + 0.02)
    body = bytes([lora.MC_PUSH_RX_LOG, 30 & 0xFF, (-104) & 0xFF]) + raw
    port.feed(b">" + struct.pack("<H", len(body)) + body)
    noise = bytes([lora.MC_PUSH_RX_LOG, 8, (-110) & 0xFF, (5 << 2) | 1, 0]) + b"x" * 20
    port.feed(b">" + struct.pack("<H", len(noise)) + noise)
    contact = bytes([lora.MC_CONTACT]) + bytes([5]) * 32 + bytes([1, 0, 0xFF]) + bytes(64) + \
        b"Jo".ljust(32, b"\0") + struct.pack("<Iii", int(time.time()) - 60, int(HOME[0] * 1e6), int(HOME[1] * 1e6))
    port.feed(b">" + struct.pack("<H", len(contact)) + contact)
    for _ in range(20):
        radio.step()
    node = hub.node(("meshcore", public[:8].hex()))
    assert node["live"] and node["name"] == "Ridge Rpt" and node["role"] == "REPEATER" and node["hops"] == 2
    assert node["rssi"] == -104 and node["snr"] == 7.5 and node["public_key"] == public.hex()
    assert node["position"][0] == pytest.approx(HOME[0] - 0.01)
    jo = hub.node(("meshcore", (bytes([5]) * 8).hex()))
    assert jo is not None and not jo["live"] and jo["name"] == "Jo" and jo["role"] == "COMPANION"
    kinds = [p["kind"] for p in hub.recent()]
    assert kinds == ["group_text", "advert"]
    # Only the three asking commands ever go to a companion radio.
    for data in port.written:
        if data.startswith(b"<"):
            assert data[3] in lora.MC_SAFE
    with pytest.raises(ValueError):
        lora.frame_meshcore(bytes([7]))     # CMD_SEND_SELF_ADVERT would transmit
    done = hub.close_segment()
    data = mesh.load(next(p for p in done if mesh.is_mesh(p)))
    assert mesh.wdgwars_records(data)[0]["public_key"] == public.hex()


def test_ports_of_nodes_gps_and_other_owners_are_never_asked(hub, tmp_path, monkeypatch):
    sys_tty, dev = tmp_path / "tty", tmp_path / "dev"
    usb = sys_tty / "ttyUSB0" / "device"
    usb.mkdir(parents=True)
    (usb / "idVendor").write_text("10c4\n")
    (usb / "idProduct").write_text("ea60\n")
    (usb / "product").write_text("CP2102 USB to UART Bridge Controller\n")
    dev.mkdir()
    (dev / "ttyUSB0").write_text("")
    hub.sys_tty, hub.dev, hub.by_id = sys_tty, dev, tmp_path / "none"
    found = hub.candidates()
    assert len(found) == 1 and found[0][3] == "10c4:ea60" and "CP2102" in found[0][4]
    real = found[0][2]
    asked = []
    monkeypatch.setattr(hub, "probe", lambda path, real, product="": asked.append(real) or False)
    hub.factory = object
    hub.scan()
    assert asked == []                                   # left to the GPS and the node hub first
    hub._seen[real] -= lora.SETTLE_SECONDS + 1
    for mark in ("node", "gps", "dragon"):
        hardware.mark_port(real, mark)
        hub.scan()
        hardware.mark_port(real, None)
    assert hardware.hold_port(real, "gps")
    hub.scan()
    hardware.let_go_port(real, "gps")
    assert asked == []
    hub.gps_source = lambda: str(dev / "ttyUSB0")
    hub.scan()
    assert asked == []
    hub.gps_source = lambda: "auto"
    hub.scan()
    assert asked == [real]
    hub.scan()
    assert asked == [real]                               # and asked again only later
    hub.enabled = False
    hub._tries.clear()
    hub.scan()
    assert asked == [real]


def test_each_wardrive_gets_its_own_lora_logs_beside_its_wigle_log(hub, tmp_path):
    logs = tmp_path / "logs"
    drive = [None]
    hub.active_log = lambda: drive[0]
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    port.feed(from_radio(packet(3, position(*HOME))))
    radio.step()
    hub.tick()
    first = hub.segment.stem
    drive[0] = logs / "quartermaster_20261129-120000.wigle.csv"
    hub.tick()
    assert (logs / (first + ".lora.jsonl")).exists() and (logs / (first + ".mesh.json.gz")).exists()
    port.feed(from_radio(packet(3, position(*HOME), rssi=-80)))
    radio.step()
    drive[0] = None
    hub.tick()
    assert (logs / "quartermaster_20261129-120000.lora.jsonl").exists()
    assert (logs / "quartermaster_20261129-120000.mesh.json.gz").exists()
    assert (logs / "quartermaster_20261129-120000.mesh.csv").exists()


def test_listening_without_a_wardrive_is_saved_every_hour_and_on_request(hub, tmp_path, monkeypatch):
    logs, told, drive = tmp_path / "logs", [], [None]
    hub.on_saved = lambda: told.append(1)
    hub.active_log = lambda: drive[0]
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)

    def hear():
        port.feed(from_radio(packet(3, position(*HOME))))
        radio.step()
    hear()
    hub.tick()
    assert hub.status()["keeping"] == 1 and not told and not list(logs.glob("*.mesh.json.gz"))
    hub.segment.opened -= lora.ROLL_SECONDS
    hub.tick()
    assert len(list(logs.glob("*.mesh.json.gz"))) == 1 and len(told) == 1
    assert hub.status()["keeping"] == 0 and hub.status()["saved_at"]
    assert hub.save_now() == [] and len(told) == 1              # nothing new to save
    hear()
    assert any(path.name.endswith(".mesh.json.gz") for path in hub.save_now()) and len(told) == 2
    # A wardrive keeps its nodes in one file, however long it takes.
    drive[0] = logs / "quartermaster_20261129-120000.wigle.csv"
    hub.tick()
    hear()
    hub.segment.opened -= lora.ROLL_SECONDS
    hub.tick()
    assert hub.save_now() == [] and len(told) == 2 and hub.status()["driving"]


def test_a_crash_loses_no_lora_log(tmp_path):
    logs = tmp_path / "logs"
    hub = lora.Hub(logs, gps=fix, threads=False)
    port = FakePort(meshtastic_device)
    radio = plug(hub, port)
    port.feed(from_radio(packet(4, user(SOURCE, "Sam", "SAM"))))
    radio.step()
    hub.segment.checkpoint(time.time(), force=True)
    stem = hub.segment.stem
    radio.stop()
    hub.segment._out.close()     # the power goes: nothing is finished
    assert list(logs.glob(".qmdesk-lora_*.mesh.part")) and list(logs.glob(".qmdesk-lora_*.jsonl.part"))
    again = lora.Hub(logs, gps=fix, threads=False)
    again.start()
    assert (logs / (stem + ".lora.jsonl")).exists()
    with gzip.open(logs / (stem + ".mesh.json.gz")) as f:
        assert json.load(f)["nodes"][0]["name"] == "Sam"
    assert not list(logs.glob(".qmdesk-lora_*"))
    # The engine's own recovery never touches a LoRa journal, so the two cannot finish one log twice.
    assert not any(p.match(mesh.JOURNAL_GLOB) for p in logs.iterdir())


def test_nothing_heard_writes_nothing(hub, tmp_path):
    plug(hub, FakePort(meshtastic_device))
    hub.tick()
    assert hub.close_segment() == []
    assert not (tmp_path / "logs").exists() or not list((tmp_path / "logs").iterdir())


def test_unplugging_a_radio_lets_its_port_go(hub):
    port = FakePort(meshtastic_device)
    changes = []
    hub.on_change = lambda kind, name: changes.append(kind)
    hub.factory = lambda *a, **k: port
    hub.threads = True
    assert hub.probe("/dev/ttyACM8", "/dev/ttyACM8")
    radio = hub.radios["/dev/ttyACM8"]
    port.close()
    radio._thread.join(2)
    assert "/dev/ttyACM8" not in hub.radios and changes == ["added", "removed"]
    assert hardware.port_holder("/dev/ttyACM8") is None and hardware.port_mark("/dev/ttyACM8") is None
