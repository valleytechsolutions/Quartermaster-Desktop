"""Real on-air Meshtastic and MeshCore frames built from made-up nodes, for the demo, screenshots and tests. Nothing
here is real traffic; the frames go through the same decoder and logs as live capture.

From LORA Tunnel for the CardputerZero (lora_tunnel_zero/demo.py), copyright 2026 Valleytech Solutions, MIT license.
"""

import hashlib
import hmac
import struct
import time

from .decode import DEFAULT_MESHTASTIC_KEY, PUBLIC_MESHCORE_KEY

MT_NODES = [
    (0x9e2a51c4, "Ridge Relay", "RDG", 2, 43),
    (0x4b10d7aa, "Trail Walker", "TRLW", 0, 9),
    (0x71c3e002, "Mill Pond", "MILL", 3, 4),
    (0x2fd84b19, "Base Camp", "BASE", 0, 31),
    (0x88a1f5e7, "Solar Node 7", "SN7", 6, 50),
]
MC_NODES = [("Hilltop Rptr", 2), ("Mobile K7", 1), ("Room Server", 3)]
TEXTS = ["anyone on LongFast?", "copy, 3 bars here", "heading to the ridge",
         "net check-in 19:00", "battery at 40%", "signal test 1 2 3"]


def _varint(number):
    out = bytearray()
    while number > 127:
        out.append((number & 127) | 128)
        number >>= 7
    out.append(number)
    return bytes(out)


def _field(number, data):
    return _varint(number << 3 | 2) + _varint(len(data)) + data


def _fixed32(number, value):
    return _varint(number << 3 | 5) + struct.pack("<i", value)


def _uint(number, value):
    return _varint(number << 3) + _varint(value)


def _aes_ctr(key, nonce, data):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    enc = Cipher(algorithms.AES(key), modes.CTR(nonce)).encryptor()
    return enc.update(data) + enc.finalize()


def _aes_ecb(key, data):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(data) + enc.finalize()


def meshtastic_frame(source, port, payload, packet_id, channel="LongFast", hops=(3, 3)):
    data = _uint(1, port) + _field(2, payload)
    nonce = struct.pack("<QII", packet_id, source, 0)
    channel_hash = 0
    for byte in channel.encode() + DEFAULT_MESHTASTIC_KEY:
        channel_hash ^= byte
    hop_limit, hop_start = hops
    flags = (hop_limit & 7) | (hop_start << 5)
    header = struct.pack("<IIIBBBB", 0xFFFFFFFF, source, packet_id, flags, channel_hash, 0, source & 0xFF)
    return header + _aes_ctr(DEFAULT_MESHTASTIC_KEY, nonce, data)


class _MeshCoreIdentity:
    def __init__(self, name, kind, seed):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        self.name, self.kind = name, kind
        self.key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed).digest())
        self.public = self.key.public_key().public_bytes(serialization.Encoding.Raw,
                                                          serialization.PublicFormat.Raw)

    def advert(self, lat, lon):
        flags = self.kind | 0x10 | 0x80
        app = bytes([flags]) + struct.pack("<ii", int(lat * 1e6), int(lon * 1e6)) + self.name.encode()
        stamp = struct.pack("<I", int(time.time()))
        signature = self.key.sign(self.public + stamp + app)
        return bytes([(4 << 2) | 1, 0x00]) + self.public + stamp + signature + app


def meshcore_group_text(sender, text):
    key = PUBLIC_MESHCORE_KEY
    plain = struct.pack("<I", int(time.time())) + b"\x00" + ("%s: %s" % (sender, text)).encode()
    plain += b"\x00" * (-len(plain) % 16)
    cipher = _aes_ecb(key[:16], plain)
    mac = hmac.new(key, cipher, hashlib.sha256).digest()[:2]
    channel = hashlib.sha256(key).digest()[0]
    return bytes([(5 << 2) | 1, 0x01, 0x5a]) + bytes([channel]) + mac + cipher


MeshCoreIdentity = _MeshCoreIdentity


def _mt_data(node, data, r, packet, label, destination=0xFFFFFFFF):
    nonce = struct.pack("<QII", packet, node, 0)
    channel_hash = 0
    for byte in label.encode() + DEFAULT_MESHTASTIC_KEY:
        channel_hash ^= byte
    hop_start = 3
    flags = (r.randint(0, hop_start) & 7) | (hop_start << 5)
    header = struct.pack("<IIIBBBB", destination, node, packet, flags, channel_hash, 0, node & 0xFF)
    return header + _aes_ctr(DEFAULT_MESHTASTIC_KEY, nonce, data)


class Synth:
    """One made-up neighbourhood's traffic: next(protocol, label) is the next frame on that channel."""

    def __init__(self, r, base):
        self.random, self.base, self.packet = r, base, r.randint(1, 1 << 20)
        self.mc = [MeshCoreIdentity(name, kind, name.encode()) for name, kind in MC_NODES]
        # Each node stays where it is: a fixed spot around the base, a few metres of GPS wander on top.
        self.spots = {key: (base[0] + r.uniform(-0.012, 0.012), base[1] + r.uniform(-0.016, 0.016))
                      for key in [n[0] for n in MT_NODES] + [name for name, _ in MC_NODES]}

    def _spot(self, key):
        lat, lon = self.spots[key]
        return lat + self.random.uniform(-0.0002, 0.0002), lon + self.random.uniform(-0.0002, 0.0002)

    def next(self, protocol, label="LongFast"):
        r = self.random
        self.packet += r.randint(1, 40)
        if protocol == "meshcore":
            ident = r.choice(self.mc)
            if r.random() < 0.55:
                return ident.advert(*self._spot(ident.name))
            return meshcore_group_text(ident.name, r.choice(TEXTS))
        node, name, short, role, hw = r.choice(MT_NODES)
        choice = r.random()
        f32 = lambda number, value: _varint(number << 3 | 5) + struct.pack("<f", value)  # noqa: E731
        u32 = lambda number, value: _varint(number << 3 | 5) + struct.pack("<I", value)  # noqa: E731
        if choice < 0.2:
            payload = (_field(1, ("!%08x" % node).encode()) + _field(2, name.encode())
                       + _field(3, short.encode()) + _uint(5, hw) + _uint(7, role))
            port = 4
        elif choice < 0.4:
            lat, lon = self._spot(node)
            payload = (_fixed32(1, int(lat * 1e7)) + _fixed32(2, int(lon * 1e7)) + _uint(3, r.randint(5, 400))
                       + _uint(19, r.randint(4, 14)))
            port = 3
        elif choice < 0.55:
            device = (_uint(1, r.randint(20, 100)) + f32(2, r.uniform(3.6, 4.2)) + f32(3, r.uniform(1, 30))
                      + _uint(5, r.randint(100, 900000)))
            payload, port = _field(2, device), 67
        elif choice < 0.62:
            env = f32(1, r.uniform(8, 31)) + f32(2, r.uniform(20, 80)) + f32(3, r.uniform(995, 1025))
            payload, port = _field(3, env), 67
        elif choice < 0.69:
            neighbors = b"".join(_field(4, _uint(1, other[0]) + f32(2, round(r.uniform(-12, 10), 2)))
                                 for other in MT_NODES if other[0] != node and r.random() < 0.7)
            payload, port = _uint(1, node) + _uint(3, 900) + neighbors, 71
        elif choice < 0.75:
            others = [other[0] for other in MT_NODES if other[0] != node]
            r.shuffle(others)
            destination, hops = others[0], others[1:1 + r.randint(1, 3)]
            payload = (_field(1, b"".join(struct.pack("<I", h) for h in hops))
                       + _field(2, b"".join(_varint(r.randint(-40, 40) & 0xFFFFFFFFFFFFFFFF)
                                            for _ in range(len(hops) + 1))))
            data = _uint(1, 70) + _field(2, payload) + u32(6, r.randint(1, 0xFFFFFFF))
            return _mt_data(node, data, r, self.packet, label, destination)
        elif choice < 0.8:
            payload = (_field(1, name.encode()) + _field(2, short.encode()) + _uint(3, role) + _uint(4, hw)
                       + _field(5, b"2.7.15.567b8ea") + _uint(6, 1) + _uint(7, 0) + _uint(8, 1)
                       + _fixed32(9, int(self.spots[node][0] * 1e7))
                       + _fixed32(10, int(self.spots[node][1] * 1e7)) + _uint(13, r.randint(5, 40)))
            port = 73
        else:
            payload, port = r.choice(TEXTS).encode(), 1
        return meshtastic_frame(node, port, payload, self.packet, label, (r.randint(0, 3), 3))
