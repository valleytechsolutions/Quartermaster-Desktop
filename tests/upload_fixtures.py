"""Synthetic fixtures for upload protocol and recovery regression tests."""

from quartermaster import mesh

FIX = {"valid": True, "latitude": 25.1234567, "longitude": -77.7654321, "altMSL": 101.26, "hdop": 0.9, "age_seconds": 0.4}
NOW = 1795000000

def plane(code, lat=None, lon=None, **fields):
    """One aircraft as readsb reports it."""
    found = {"hex": code, "flight": "TST%s  " % code[-3:].upper(), "alt_baro": 32000, "gs": 451.2, "track": 87.5,
             "squawk": "1200", "category": "A3", "rssi": -18.4, "messages": 80, "seen": 0.4}
    if lat is not None:
        found.update(lat=lat, lon=lon, seen_pos=0.8)
    found.update(fields)
    return found


def folder(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


def sighting(network="meshtastic", node="1a2b3c4d", **fields):
    return dict({"network": network, "node": node, "via_mqtt": False, "hops": 0}, **fields)


def heard_store():
    store = mesh.Mesh()
    place = (25.07805, -77.34312, 4.0)
    key = "ab" * 32
    store.hear(sighting(name="Hilltop Rptr", short_name="HTR", role="ROUTER", position=(25.1, -77.4)), -92.5, 6.25,
               NOW, place)
    store.hear(sighting(node="0badcafe", name="Pocket"), -101, -3.5, NOW + 5, None)
    store.hear(sighting("meshcore", key[:16], public_key=key, role="REPEATER", name="Ridge",
                        position=(25.3, -77.6), hops=2), -110, -8, NOW + 9, place)
    return store


def mesh_file(tmp_path, store=None):
    path = folder(tmp_path) / "quartermaster_20261118-110640.mesh.json.gz"
    mesh.write(path, store or heard_store(), NOW + 60)
    return path
