"""Raw LoRa capture the way Kismet's lorapipe source does it: the channel plan, the LoRaPipe serial protocol, a radio
that hops and hears, the decoders (Meshtastic AES-CTR, MeshCore group channels and signed adverts), the keys you add,
the LoRaTAP PCAP and the CSV/KML exports. A LoRaPipe radio is only ever told to listen."""

import csv
import hashlib
import json
import random
import struct
import time

import pytest

from qmdesk import lora, loraexport, lorapipe, meshdecode
from qmdesk.meshdecode import synth

HOME = (42.3601, -71.0589)


# The channel plan
@pytest.mark.parametrize("preset, mhz", [("LONG_FAST", 906.875), ("LONG_SLOW", 905.3125), ("MEDIUM_FAST", 913.125),
                                         ("MEDIUM_SLOW", 914.875), ("SHORT_FAST", 918.875), ("SHORT_SLOW", 920.625),
                                         ("LONG_MODERATE", 902.6875), ("SHORT_TURBO", 926.75)])
def test_meshtastic_default_slots_in_the_us_match_the_firmware(preset, mhz):
    channel = lorapipe.parse("meshtastic-US-" + preset)
    assert channel.mhz == pytest.approx(mhz) and channel.sync_word == lorapipe.MESHTASTIC_SYNC
    assert channel.id == "meshtastic-US-" + preset


def test_europe_has_no_turbo_presets_and_meshcore_its_own_list():
    ids = [c.id for c in lorapipe.channels("EU_868")]
    assert "meshtastic-EU_868-LONG_FAST" in ids and not any("TURBO" in i for i in ids)
    assert lorapipe.parse("meshtastic-EU_868-LONG_FAST").mhz == pytest.approx(869.525)
    narrow = lorapipe.parse("meshcore-EU_868-NARROW")
    assert narrow.sync_word == lorapipe.MESHCORE_SYNC and narrow.khz == 62.5 and narrow.spreading_factor == 8
    assert lorapipe.channels("Atlantis") == []


def test_kismet_names_and_raw_settings():
    assert lorapipe.parse("Meshtastic-us-LongFast").id == "meshtastic-US-LONG_FAST"     # any case, no underscores
    assert lorapipe.parse("longfast", "EU_868").id == "meshtastic-EU_868-LONG_FAST"    # the region decides
    raw = lorapipe.parse("906.875-250-11-5-2b")
    assert (raw.protocol, raw.frequency_hz, raw.bandwidth_hz, raw.sync_word) == ("meshtastic", 906875000, 250000, 0x2B)
    core = lorapipe.parse("meshcore-919.500-500-10-5")
    assert core.protocol == "meshcore" and core.sync_word == 0x12 and core.label == "919.500 MHz"
    other = lorapipe.parse("915.000-125-9-5-34")
    assert other.protocol == "" and other.sync_word == 0x34
    for bad in ("906.875-250-11-5", "906.875-300-11-5-2b", "906.875-250-13-5-2b", "5000-250-11-5-2b", "LongFastest",
                "906.875-250-11-5-2b; reboot"):
        with pytest.raises(ValueError):
            lorapipe.parse(bad)
    assert raw.command() == "tempradio 906.875000,250,11,5,2b,5"
    assert lorapipe.parse("meshtastic-US-LONG_MODERATE").settings == "902.6875 MHz · 125 kHz · SF11 · CR4/8"


def test_hopping_lists_each_channel_once_and_by_protocol():
    hop = lorapipe.hop_list("EU_868", "hop")
    airs = [c.air for c in hop]
    assert len(airs) == len(set(airs))                       # same frequency, bandwidth, SF and sync: heard once
    assert "meshcore-EU_868-DEFAULT" not in [c.id for c in hop]   # Kismet leaves it out: CR only differs
    assert all(c.protocol == "meshtastic" for c in lorapipe.hop_list("US", "meshtastic"))
    assert all(c.protocol == "meshcore" for c in lorapipe.hop_list("US", "meshcore"))
    chosen = lorapipe.parse("meshcore-US-NARROW")
    assert lorapipe.hop_list("US", "lock", chosen) == [chosen]
    assert lorapipe.default_channel("US").id == "meshtastic-US-LONG_FAST"
    assert lorapipe.region_for("de") == "EU_868" and lorapipe.region_for("CA") == "US" and lorapipe.region_for("") == ""
    assert lorapipe.dwell(2) == lorapipe.MIN_DWELL and lorapipe.dwell(9999) == lorapipe.MAX_DWELL
    assert lorapipe.dwell("x") == lorapipe.DEFAULT_DWELL


# The serial protocol
def test_rxlog_lines():
    assert lorapipe.parse_rxlog("123456,RXLOG,-97.5,6.25,0a0b0c\r\n") == (123456, -97.5, 6.25, b"\x0a\x0b\x0c")
    assert lorapipe.parse_rxlog(b"77,RXLOG,-120,-12.5,FF00") == (77, -120.0, -12.5, b"\xff\x00")
    assert lorapipe.parse_rxlog("rxlog on\r77,RXLOG,-90,1,00") == (77, -90.0, 1.0, b"\x00")   # after an echo
    for bad in ("77,RXLOG,-90,1,abc", "77,RXLOG,-900,1,00", "77,RXLOG,nan,1,00", "RXLOG,-90,1,00", "",
                "77,RXLOG,-90,1," + "00" * 300, b"\xff\xfe"):
        assert lorapipe.parse_rxlog(bad) is None
    assert lorapipe.reply_of(b"ver\r\n  -> v1.9.1 (Build: 01-Dec-2026)\r\n") == "v1.9.1 (Build: 01-Dec-2026)"
    assert lorapipe.reply_of("nothing here") is None


class PipePort:
    """A serial port with LoRaPipe on the other end. Anything written that is not its command line is ignored, as the
    firmware does. frames() queues RXLOG lines."""

    def __init__(self, lorapipe_cli=True):
        self.cli = lorapipe_cli
        self.written = []
        self.queue = bytearray()
        self.closed = False

    def write(self, data):
        self.written.append(bytes(data))
        text = bytes(data).decode("ascii", errors="replace").strip()
        if text == "ver":
            self.queue += b"ver\r\n  -> v1.9.1 (Build: 01-Dec-2026)\r\n"
        elif text in ("rxlog on", "rxlog off"):
            self.queue += (b"  -> %s\r\n" % text.encode()) if self.cli else b"  -> Unknown command\r\n"
        elif text.startswith("tempradio "):
            self.queue += b"  -> OK - temp params for 5 mins\r\n"
        return len(data)

    def frame(self, raw, rssi=-97.0, snr=6.25):
        self.queue += b"%d,RXLOG,%.1f,%.2f,%s\r\n" % (int(time.monotonic() * 1000), rssi, snr, raw.hex().encode())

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
        pass

    def close(self):
        self.closed = True


def test_probe_tells_lorapipe_from_a_meshcore_repeater_and_from_nothing():
    assert lorapipe.probe(PipePort(), wait=1.0) == ("v1.9.1 (Build: 01-Dec-2026)", True)
    assert lorapipe.probe(PipePort(lorapipe_cli=False), wait=1.0) == ("v1.9.1 (Build: 01-Dec-2026)", False)

    class Silent(PipePort):
        def write(self, data):
            return len(data)
    assert lorapipe.probe(Silent(), wait=0.5) is None


# A LoRaPipe radio on the hub
def fix():
    return {"valid": True, "latitude": HOME[0], "longitude": HOME[1], "hdop": 0.9, "age_seconds": 0.1}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(lora.MeshtasticRadio, "probe", staticmethod(lambda port: None))
    monkeypatch.setattr(lora.MeshCoreRadio, "probe", staticmethod(lambda port: None))
    monkeypatch.setattr(lorapipe, "SETTLE_SECONDS", 0.0)
    changes = []
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, sys_usb=tmp_path / "no-usb",
                   sys_tty=tmp_path / "no-tty", on_change=lambda kind, name: changes.append((kind, name)),
                   capture={"region": "US", "mode": "lock", "channel": "meshtastic-US-LONG_FAST", "dwell": 30})
    hub.changes = changes
    yield hub
    for radio in list(hub.radios.values()):
        radio.stop()


def plug(hub, port, real="/dev/ttyACM5"):
    from quartermaster import hardware
    hub.factory = lambda *a, **k: port
    try:
        assert hub.probe(real, real, "Heltec V3")
        return hub.radios[real]
    finally:
        hardware.forget_ports([real])


def text_frame(text, key=meshdecode.DEFAULT_MESHTASTIC_KEY, channel="LongFast", source=0x1234abcd, packet=4242,
               hops=(3, 3)):
    """A Meshtastic text message as it goes over the air, on a channel with that name and key."""
    data = synth._uint(1, 1) + synth._field(2, text.encode())
    nonce = struct.pack("<QII", packet, source, 0)
    channel_hash = 0
    for byte in channel.encode() + key:
        channel_hash ^= byte
    hop_limit, hop_start = hops
    header = struct.pack("<IIIBBBB", 0xFFFFFFFF, source, packet, (hop_limit & 7) | (hop_start << 5), channel_hash,
                         0, source & 0xFF)
    return header + synth._aes_ctr(key, nonce, data)


def nodeinfo_frame(source=0x0badc0de, name="Ridge Hiker", short="RDGE"):
    payload = (synth._field(1, ("!%08x" % source).encode()) + synth._field(2, name.encode()) +
               synth._field(3, short.encode()) + synth._uint(5, 43) + synth._uint(7, 0))
    return synth.meshtastic_frame(source, 4, payload, 777)


def test_a_lorapipe_radio_tunes_listens_decodes_and_never_transmits(hub, tmp_path):
    port = PipePort()
    radio = plug(hub, port)
    assert radio.kind == lora.LORAPIPE and radio.firmware.startswith("v1.9.1") and radio.transmit is False
    radio.step()                                            # takes up the plan: LongFast, as the Capture tab says
    assert radio.channel.id == "meshtastic-US-LONG_FAST" and radio.retunes == 1
    port.frame(nodeinfo_frame())
    radio.step()
    node = hub.node(("meshtastic", "0badc0de"))
    assert node["name"] == "Ridge Hiker" and node["short"] == "RDGE"
    assert radio.counts["meshtastic-US-LONG_FAST"]["decoded"] == 1
    # What a LoRaPipe radio is ever told: its version, rxlog on and off, and receive settings that lapse.
    said = {w.decode().strip().split(" ")[0] for w in port.written if w.strip()}
    assert said <= {"ver", "rxlog", "tempradio"}
    # A new plan from the Capture tab is taken up by the radio's own thread.
    assert hub.set_capture(mode="hop") == (True, "")
    radio.step()
    assert len(radio.plan) > 5 and radio.channel.id == radio.plan[0].id
    radio.hop(1)
    radio.step()
    assert radio.channel.id == radio.plan[1].id
    st = radio.info()
    assert st["channel_label"] and st["hop_in"] is not None and st["counts"]


def test_every_frame_goes_to_the_pcap_and_no_text_to_the_log(hub, tmp_path):
    port = PipePort()
    radio = plug(hub, port)
    radio.step()
    port.frame(text_frame("meet at the water tower"))
    port.frame(text_frame("meet at the water tower", hops=(2, 3)))   # the same message, passed on by a repeater
    radio.step()
    radio.step()
    heard = [c for c in hub.conversations() if c["kind"] == "heard"]
    assert len(heard) == 1 and heard[0]["label"] == "# LongFast"
    assert [m["text"] for m in hub.thread(heard[0]["id"])] == ["meet at the water tower"]    # once, not twice
    done = hub.close_segment()
    jsonl = next(p for p in done if p.name.endswith(".lora.jsonl"))
    pcap = next(p for p in done if p.name.endswith(".lora.pcap"))
    assert "water tower" not in jsonl.read_text()
    data = pcap.read_bytes()
    magic, _, _, _, _, _, linktype = struct.unpack("<IHHIIII", data[:24])
    assert magic == 0xA1B2C3D4 and linktype == 270                   # LoRaTAP, as Wireshark reads it
    records, at = 0, 24
    while at < len(data):
        _, _, size, _ = struct.unpack("<IIII", data[at:at + 16])
        frame = data[at + 16:at + 16 + size]
        assert struct.unpack(">I", frame[4:8])[0] == 906875000   # the channel the frame was heard on
        records += 1
        at += 16 + size
    assert records == 2


def test_channel_keys_you_add_decode_private_channels(hub):
    port = PipePort()
    radio = plug(hub, port)
    radio.step()
    key = bytes(range(100, 116))
    port.frame(text_frame("private hello", key=key, channel="Convoy", packet=9001))
    radio.step()
    assert hub.recent(1)[0]["kind"] == "encrypted" and hub.decoded["encrypted"] == 1
    hub.keys_changed([{"protocol": "meshtastic", "name": "Convoy", "key": meshdecode.key_text(key)}])
    port.frame(text_frame("private hello again", key=key, channel="Convoy", packet=9002))
    radio.step()
    assert hub.recent(1)[0]["kind"] == "text"
    heard = next(c for c in hub.conversations() if c["kind"] == "heard")
    assert heard["label"] == "# Convoy" and hub.thread(heard["id"])[-1]["text"] == "private hello again"
    # Keys never reach a log or the page: the channel list is names only.
    assert all("key" not in c for c in radio.channel_list())


def test_meshcore_adverts_hashtag_channels_and_forged_signatures(hub):
    port = PipePort()
    radio = plug(hub, port)
    assert hub.set_capture(channel="meshcore-US-NARROW") == (True, "")
    radio.step()
    assert radio.channel.protocol == "meshcore"
    ident = synth.MeshCoreIdentity("Hilltop Room", 3, b"hilltop")
    advert = ident.advert(*HOME)
    port.frame(advert)
    radio.step()
    key = ident.public.hex()
    node = hub.node(("meshcore", key[:16]))
    assert node["name"] == "Hilltop Room" and node["public_key"] == key
    # Someone sending adverts in its name: the signature does not match, and you are told (Kismet's MESHCOREBADSIG).
    forged = bytearray(advert)
    forged[2 + 32 + 4 + 10] ^= 0xFF
    port.frame(bytes(forged))
    radio.step()
    assert hub.forged == 1 and any(kind == "forged" for kind, _ in hub.changes)
    # A #hashtag channel's key is the first 16 bytes of SHA-256 of its name.
    assert meshdecode.hashtag_secret("wardrive") == hashlib.sha256(b"#wardrive").digest()[:16]
    port.frame(synth.meshcore_group_text("Hilltop Room", "net check in 5"))
    radio.step()
    heard = next(c for c in hub.conversations() if c["kind"] == "heard")
    last = hub.thread(heard["id"])[-1]
    assert last["name"] == "Hilltop Room" and last["text"] == "net check in 5"


def test_keys_typed_or_pasted():
    assert meshdecode.key_bytes("AQ==", "meshtastic") == meshdecode.DEFAULT_MESHTASTIC_KEY
    assert meshdecode.key_bytes("none", "meshtastic") == b""
    assert len(meshdecode.key_bytes("Ag==", "meshtastic")) == 16              # the simple keys 2..10
    raw = bytes(range(32))
    assert meshdecode.key_bytes(meshdecode.key_text(raw), "meshtastic") == raw
    assert meshdecode.key_bytes(raw[:16].hex(), "meshcore") == raw[:16]
    for bad, protocol in (("not a key", "meshtastic"), (meshdecode.key_text(raw), "meshcore"),
                          (meshdecode.key_text(b"x" * 8), "meshtastic")):
        with pytest.raises(ValueError):
            meshdecode.key_bytes(bad, protocol)
    assert len(meshdecode.new_key(32)) == 32 and meshdecode.new_key() != meshdecode.new_key()


def test_exports_are_csv_and_kml(tmp_path):
    rows = [{"network": "meshtastic", "id": "0badc0de", "name": "Ridge <Hiker>", "short": "RDGE", "role": "CLIENT",
             "hw": "HELTEC_V3", "first": 1700000000, "last": 1700000100, "packets": 4, "best_rssi": -91,
             "best_snr": 7.5, "min_hops": 0, "battery": 80, "voltage": 4.01, "position": (42.36, -71.05),
             "strongest": (42.35, -71.06), "public_key": ""},
            {"network": "meshcore", "id": "c0ffee11d00d4b1d", "name": "", "short": "", "role": "REPEATER",
             "known": 1700000050, "packets": 1, "position": None, "strongest": None}]
    log = tmp_path / "a.lora.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in (
        {"rec": "header"}, {"rec": "packet", "t": 1700000000, "network": "meshtastic", "node": "0badc0de",
                            "kind": "nodeinfo", "rssi": -91, "snr": 7.5}, "not json")) + "\n{broken\n")
    paths = loraexport.export(rows, [log, tmp_path / "missing.lora.jsonl"], tmp_path, "run")
    nodes = list(csv.DictReader(open(paths[0], encoding="utf-8")))
    assert [n["node_id"] for n in nodes] == ["0badc0de", "c0ffee11d00d4b1d"]
    assert nodes[0]["advertised_lat"] == "42.36" and nodes[0]["last_seen_utc"] == "2023-11-14T22:15:00Z"
    packets = list(csv.DictReader(open(paths[1], encoding="utf-8")))
    assert len(packets) == 1 and packets[0]["kind"] == "nodeinfo"
    kml = paths[2].read_text()
    assert kml.count("<Placemark>") == 2 and "Ridge &lt;Hiker&gt;" in kml


def test_the_demo_pipe_hears_a_made_up_neighbourhood(tmp_path):
    hub = lora.Hub(tmp_path / "logs", gps=fix, threads=False, sys_usb=tmp_path / "no-usb", sys_tty=tmp_path / "x",
                   capture={"region": "US", "mode": "hop"})
    pipe = lora.DemoPipe(hub, HOME)
    hub.radios[pipe.real] = pipe
    rnd = random.Random(3)
    for _ in range(80):
        pipe.tick(rnd)
    assert pipe.packets > 20 and hub.decoded["decoded"] == pipe.packets
    assert pipe.channel is not None and pipe.channel.id == "meshtastic-US-LONG_TURBO"
