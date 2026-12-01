"""A made-up town as a PMTiles v3 file of vector tiles, written the way the public builds are, for the offline map
tests. Also a small HTTP server that answers range requests, like the build host does."""

import gzip
import http.server
import json
import math
import threading

from qmdesk.offline import zxy_to_tileid


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def field(num, wire, payload):
    key = varint((num << 3) | wire)
    if wire == 0:
        return key + varint(payload)
    return key + varint(len(payload)) + payload


def zz(n):
    return (n << 1) ^ (n >> 63)


def geom(parts, closed):
    out, x, y = [], 0, 0
    for part in parts:
        out.append((1 << 3) | 1)
        out += [zz(part[0][0] - x), zz(part[0][1] - y)]
        x, y = part[0]
        out.append(((len(part) - 1) << 3) | 2)
        for px, py in part[1:]:
            out += [zz(px - x), zz(py - y)]
            x, y = px, py
        if closed:
            out.append((1 << 3) | 7)
    return out


def layer(name, features):
    """features: [(type, {props}, parts)]"""
    keys, values, body = [], [], b""
    for kind, props, parts in features:
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in values:
                values.append(v)
            tags += [keys.index(k), values.index(v)]
        packed = b"".join(varint(t) for t in tags)
        g = b"".join(varint(c) for c in geom(parts, kind == 3))
        body += field(2, 2, field(2, 2, packed) + field(3, 0, kind) + field(4, 2, g))
    out = field(15, 0, 2) + field(1, 2, name.encode())
    out += body
    out += b"".join(field(3, 2, k.encode()) for k in keys)
    out += b"".join(field(4, 2, field(1, 2, str(v).encode())) for v in values)
    out += field(5, 0, 4096)
    return field(3, 2, out)


def town_tile(z, x, y):
    """Streets every 512 units, a park, a lake, some buildings and a place name, in every tile."""
    roads = []
    for i in range(0, 4097, 512):
        kind = "major_road" if i == 2048 else "minor_road"
        name = "Main Street" if i == 2048 else "Elm %d" % i
        # Real tiles keep a point where streets meet, so the fixture does too.
        cross = [-64] + list(range(0, 4097, 512)) + [4160]
        roads.append((2, {"kind": kind, "name": name}, [[(i, c) for c in cross]]))
        roads.append((2, {"kind": kind, "name": name + " Ave"}, [[(c, i) for c in cross]]))
    data = layer("roads", roads)
    data += layer("landuse", [(3, {"kind": "park"}, [[(600, 600), (1400, 600), (1400, 1400), (600, 1400)]])])
    data += layer("water", [(3, {"kind": "lake"}, [[(2600, 2600), (3600, 2600), (3600, 3600), (2600, 3600)]])])
    data += layer("buildings", [(3, {}, [[(100 + i, 100), (400 + i, 100), (400 + i, 400), (100 + i, 400)]])
                                for i in range(0, 4096, 1024)])
    data += layer("places", [(1, {"kind": "locality", "name": "Testville"}, [[(1800, 1800)]])])
    return gzip.compress(data)


def tiles_over(bbox, maxzoom):
    from qmdesk.offline import tile_range
    out = []
    for z in range(maxzoom + 1):
        x0, y0, x1, y1 = tile_range(bbox, z)
        out += [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return out


def directory(entries):
    out = varint(len(entries))
    last = 0
    for tid, _, _, _ in entries:
        out += varint(tid - last)
        last = tid
    out += b"".join(varint(e[3]) for e in entries)
    out += b"".join(varint(e[2]) for e in entries)
    for i, e in enumerate(entries):
        prev = entries[i - 1] if i else None
        out += varint(0 if prev is not None and e[3] and prev[3] and e[1] == prev[1] + prev[2] else e[1] + 1)
    return gzip.compress(out)


def write_pmtiles(path, tiles, leaf_size=40, bounds=(-180, -85, 180, 85)):
    """tiles: {(z, x, y): bytes}. Splits the index into leaf directories so those are read too."""
    data, entries = b"", []
    for tid, blob in sorted((zxy_to_tileid(*k), v) for k, v in tiles.items()):
        entries.append((tid, len(data), len(blob), 1))
        data += blob
    leaves, root = b"", []
    if len(entries) > leaf_size:
        for i in range(0, len(entries), leaf_size):
            chunk = entries[i:i + leaf_size]
            leaf = directory(chunk)
            root.append((chunk[0][0], len(leaves), len(leaf), 0))
            leaves += leaf
    else:
        root = entries
    root_dir = directory(root)
    meta = gzip.compress(json.dumps({"attribution": "© OpenStreetMap", "vector_layers": []}).encode())
    zooms = [k[0] for k in tiles]
    head = bytearray(127)
    head[0:7] = b"PMTiles"
    head[7] = 3
    root_off = 127
    meta_off = root_off + len(root_dir)
    leaf_off = meta_off + len(meta)
    data_off = leaf_off + len(leaves)
    for at, value in ((8, root_off), (16, len(root_dir)), (24, meta_off), (32, len(meta)), (40, leaf_off),
                      (48, len(leaves)), (56, data_off), (64, len(data)), (72, len(entries)), (80, len(entries)),
                      (88, len(entries))):
        head[at:at + 8] = value.to_bytes(8, "little")
    head[96], head[97], head[98], head[99] = 1, 2, 2, 1
    head[100], head[101] = min(zooms), max(zooms)
    for at, v in zip((102, 106, 110, 114), bounds):
        head[at:at + 4] = int(v * 1e7).to_bytes(4, "little", signed=True)
    with open(path, "wb") as f:
        f.write(bytes(head) + root_dir + meta + leaves + data)


def make_town(path, bbox, maxzoom=14):
    write_pmtiles(path, {k: town_tile(*k) for k in tiles_over(bbox, maxzoom)})


class RangeServer:
    """Serves one file, honouring Range like the map build host."""

    def __init__(self, path):
        blob = open(path, "rb").read()
        self.requests = 0
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests += 1
                spec = self.headers.get("Range", "")
                start, end = 0, len(blob) - 1
                if spec.startswith("bytes="):
                    a, b = spec[6:].split("-")
                    start, end = int(a), min(int(b), len(blob) - 1)
                body = blob[start:end + 1]
                self.send_response(206 if spec else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/build.pmtiles" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def lat_of_tile(y, z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << z)))))
