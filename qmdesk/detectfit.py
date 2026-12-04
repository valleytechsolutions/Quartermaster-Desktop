"""What the desktop app adds to the engine's detections, and what it corrects in them, in one place.

The engine (recon.py, drive_watch.py) is shared with the CardputerZero and synced as it is (tools/sync-engine.sh),
so nothing in it is edited: apply() wraps its two classifiers and the quick look a wardrive gives every Bluetooth
sighting, once, at start. Every rule here either needs two things to agree or reads a value only that maker has,
so that none of them alerts on a neighbour's gadget.

Added
- ADULT DEVICE: adult toys and their broadcast remotes (adult.py), a kind of its own in Recon and in wardrive
  alerts, off until it is switched on.
- Flock cameras without Deep scan. An ordinary Wi-Fi scan cannot hear a camera's probes, but it does hear what
  follows. These find a camera that is being set up, an older one and the batteries; flock-you's own notes say
  that newer cameras have the setup network switched off, so Deep scan stays the way to hear those.
  - its setup network, named Flock-XXXXXX after the end of its own address (780 of 803 such networks in
    flock-you's field data are named exactly so; the rest are imitations and placeholders, and stay weak);
  - its older battery, "FS Ext Battery", from the ten address blocks 4899 of 4907 of them are heard from;
  - its newer battery by the serial in its maker data (TN and digits), or by its name "Penguin-" and a ten
    digit serial that starts with a year code.
- A Flipper Zero that sends its service and its name is medium evidence, not weak.

Corrected (each was a false alarm, found in SquachWatch's field reports)
- Cradlepoint and Sierra Wireless routers ride in buses, ambulances and shop tills: never an Axon hint.
- A Flipper Zero is one of three services, 0x3081 to 0x3083. Service 0x3080, Flipper Devices' company number
  and its 0C:FA:22 addresses belong to the BUSY Bar desk sign.
- "Axon" inside another word (Jaxon's AirPods, Saxon, Klaxon) is not an Axon name.

Nothing here transmits, connects or asks a device anything.
"""

import re

from quartermaster import drive_watch, recon
from quartermaster.recon_vendors import VENDOR_PREFIXES

from . import adult

NOTHING = {"category": None, "confidence": recon.NONE, "payload_valid": True}
FLOCK = "flock"
# Capital letters, as every one of the 803 such networks in the field data is written.
FLOCK_NET = re.compile(r"(?:Flock|FLOCK)-([0-9A-F]{6})")
FLOCK_OWN = 0xb41e52        # the one address block registered to Flock Safety; the others are module makers'
# Silicon Labs address blocks the "FS Ext Battery" is heard from. They are a chip maker's: without the name they
# mean nothing, so they are in no other table and never hint by themselves.
BATTERY_NAME = "FS Ext Battery"
BATTERY_BLOCKS = frozenset((0x588e81, 0xec1bbd, 0x9035ea, 0xcccccc, 0xb4e3f9, 0x040d84, 0xf082c0, 0x1c34f1,
                            0x943469, 0x385b44))
XUNTONG = 0x09c8
# As they lie in an advertisement. One that has no name, that the engine knows nothing of, and that holds none of
# these three cannot meet any rule here: classify_ble hands the engine's answer back without reading it again.
XUNTONG_MARK = bytes((XUNTONG & 0xff, XUNTONG >> 8))
LOVENSE_MARK = bytes.fromhex(adult.LOVENSE_SERVICE_TAIL.replace("-", ""))[::-1]
# The rest of the adult kind's marks as they lie in an advertisement: the two makers' services (little-endian) and
# the broadcast remote's fixed bytes.
ADULT_MARKS = (LOVENSE_MARK, adult.SVAKOM_DATA, adult.REMOTE_MARK) + tuple(
    bytes.fromhex(uuid.replace("-", ""))[::-1] for uuid in adult.SERVICES)
SERIAL_DIGITS = 8           # TN and at least this many digits: fewer could be chance
PENGUIN = re.compile(r"Penguin-(?:20|21|30|31)[0-9]{8}")
FLIPPER_ZERO = frozenset((0x3081, 0x3082, 0x3083))      # black, white and transparent
BUSY_BAR_SERVICE, BUSY_BAR_COMPANY, BUSY_BAR_BLOCK = 0x3080, 0x0e29, 0x0cfa22
# The words the engine takes for an Axon name, as words: not the tail of Jaxon, Saxon, Klaxon or Maxon.
AXON_WORD = re.compile(r"(?<![A-Za-z])(?:axon|bodyworn)|^AB[234](?:$|[ _-])", re.IGNORECASE)
FLEET_BLOCKS = tuple(prefix for prefix, family, _, _ in VENDOR_PREFIXES if family == "Fleet")
ADULT_PRIORITY = 40         # on the Recon list: below hacker hardware, above the trackers
ADULT_NAMES = adult.NAMES
# The engine cuts a maker's name at 31 characters for the Cardputer's screen. Here there is room for the whole of
# "Lovense or compatible (Mini Sex Machine)": cut at 31, a Mission 2 read as a Mission.
VENDOR_ROOM = 64
_ENGINE = {}


def _made(category, confidence, evidence, vendor="", name=""):
    out = {"category": category, "label": recon.CATEGORY_LABELS[category], "confidence": confidence,
           "confidence_name": recon.CONFIDENCE_NAMES[confidence], "evidence": evidence,
           "vendor": vendor[:VENDOR_ROOM], "payload_valid": True}
    if name:
        out["name"] = name
    return out


def _nothing(result):
    out = dict(NOTHING)
    if result.get("name"):
        out["name"] = result["name"]
    return out


def fields(ad, adv_length=0):
    """(name, 128-bit services as text, 16-bit services, {company: bytes}) of an advertisement that the engine
    has already found well formed. The name is kept as broadcast: case, padding and odd characters."""
    name, wide, short, makers = "", [], set(), {}
    for kind, data in recon._segments(ad, adv_length) or ():
        data = bytes(data)
        if kind in (8, 9):
            if data and (kind == 9 or not name):
                name = data.decode("utf-8", "replace").rstrip("\x00")
        elif kind in (2, 3):
            short.update(data[at] | data[at + 1] << 8 for at in range(0, len(data) - 1, 2))
        elif kind in (6, 7):
            for at in range(0, len(data) - 15, 16):
                chunk = data[at:at + 16]
                assigned = recon._assigned_uuid16(chunk, 16)
                if assigned is None:
                    wide.append(drive_watch._uuid_text(chunk))
                else:
                    short.add(assigned)
        elif kind == 0x16:
            if len(data) >= 2:
                short.add(data[0] | data[1] << 8)
        elif kind == 0xff and len(data) >= 2:
            makers.setdefault(data[0] | data[1] << 8, data[2:])
    return name, wide, short, makers


# Corrections

def _fleet(result):
    """An in-vehicle router the engine files under Axon as a hint."""
    return result.get("hint_only") and result.get("category") == "axon"


def _flipper_claim(result):
    """The engine says Flipper by its service, its company number or its address block (not by its name)."""
    return result.get("category") == "hacker" and \
        result.get("evidence", "").startswith(("Flipper Zero service", "Flipper Devices"))


def _axon_by_name(result):
    """The engine says Axon for no more than a name (weak)."""
    return result.get("category") == "axon" and result.get("confidence") == recon.LOW and \
        "name match" in result.get("evidence", "")


def _without(ad, adv_length, names=False):
    """The advertisement without service 0x3080 and Flipper Devices' maker data, or without its names."""
    out = bytearray()
    for kind, data in recon._segments(ad, adv_length) or ():
        data = bytes(data)
        width = recon._width(kind)
        if names:
            if kind in (8, 9):
                continue
        elif kind == 0xff:
            if len(data) >= 2 and data[0] | data[1] << 8 == BUSY_BAR_COMPANY:
                continue
        elif kind in (0x16, 0x20, 0x21):
            if len(data) >= width and recon._assigned_uuid16(data[:width], width) == BUSY_BAR_SERVICE:
                continue
        elif width:
            data = b"".join(data[at:at + width] for at in range(0, len(data) - width + 1, width)
                            if recon._assigned_uuid16(data[at:at + width], width) != BUSY_BAR_SERVICE)
            if not data:
                continue
        out.extend((len(data) + 1, kind))
        out.extend(data)
    return bytes(out)


# Flock, heard without Deep scan

def battery_serial(payload):
    """The serial a Flock battery carries in Xuntong's maker data, as "TN72023022000771", or ""."""
    payload = bytes(payload)
    at = payload.find(b"TN")
    while at >= 0:
        digits = []
        for byte in payload[at + 2:at + 2 + 32]:
            if 48 <= byte <= 57:
                digits.append(chr(byte))
            elif byte not in b" #-":
                break
        if len(digits) >= SERIAL_DIGITS:
            return "TN" + "".join(digits[:20])
        at = payload.find(b"TN", at + 1)
    return ""


def _flock_ble(mac, public, name, makers):
    payload = makers.get(XUNTONG)
    if payload:
        serial = battery_serial(payload)
        if serial:
            return ("Xuntong company + Flock battery serial %s; camera presence unverified" % serial, "Xuntong")
    if name == BATTERY_NAME and public and recon._prefix(mac) in BATTERY_BLOCKS:
        return ("FS Ext Battery name from an address block Flock batteries are heard from; spoofable",
                "Flock accessory")
    if PENGUIN.fullmatch(name):
        return ("Penguin battery name with its ten-digit serial; a name can be copied", "Flock accessory")
    return None


def _flock_net(mac, ssid):
    """(confidence, evidence) for a camera's setup network, None when the name is not of that shape, and
    (LOW, ...) when it is but does not carry its own address: an imitation."""
    found = FLOCK_NET.fullmatch(ssid or "")
    if found is None:
        return None
    if mac[0] & 3 or found.group(1) != bytes(mac[3:6]).hex().upper():
        return (recon.LOW, "Flock-style name that does not end in its own address: an imitation or a placeholder")
    block = recon._prefix(mac)
    if block == FLOCK_OWN:
        return (recon.STRONG, "Flock setup network named after its own address, in Flock Safety's own address "
                              "block; spoofable")
    if block in recon._FLOCK_OUIS:
        # Three signs that agree, on a block many other gadgets share: medium until a live camera has shown more.
        return (recon.MEDIUM, "Flock setup network named after its own address, on an address block Flock "
                              "cameras are heard from; spoofable")
    return (recon.MEDIUM, "Flock setup network named after its own address; spoofable")


# The classifiers

def classify_ble(address, address_type, ad, adv_length=0):
    """recon.classify_ble, with the rules above."""
    engine = _ENGINE["ble"]
    result = engine(address, address_type, ad, adv_length)
    if not result.get("payload_valid"):
        return result
    known = result.get("category") is not None
    if not known and "name" not in result:
        raw = bytes(ad)
        if XUNTONG_MARK not in raw and not any(mark in raw for mark in ADULT_MARKS):
            return result                               # most adverts: a phone, a watch, a beacon
    name, wide, short, makers = fields(ad, adv_length)
    # The address is read only where a rule looks at it: a correction, or the battery's name.
    mac = None
    if known or name == BATTERY_NAME:
        mac = recon.parse_mac(address) if isinstance(address, str) else address
    public = mac is not None and address_type in (0, 2) and not mac[0] & 3
    # What the engine is shown. A correction takes a misleading part out of it and has what is left graded again,
    # and that can bring up another wrong answer that lay underneath: a BUSY Bar named "Jaxon's Bar" is an Axon name
    # first and a Flipper service once the name is gone. So both are tried until neither applies, each once, and a
    # part taken out stays out.
    shown, shown_length, shown_type = ad, adv_length, address_type
    busy_block = public and recon._prefix(mac) == BUSY_BAR_BLOCK
    busy = busy_block or BUSY_BAR_SERVICE in short or BUSY_BAR_COMPANY in makers
    unnamed = False
    while True:
        if busy and _flipper_claim(result):
            busy = False
            shown, shown_length = _without(shown, shown_length), 0
            if busy_block:
                shown_type = 1
        elif not unnamed and _axon_by_name(result) and not AXON_WORD.search(name):
            unnamed = True          # the name stays on the row: whatever else the advert says still counts
            shown, shown_length = _without(shown, shown_length, names=True), 0
        else:
            break
        kept = result.get("name", name)
        result = engine(address, shown_type, shown) if shown else dict(NOTHING)
        if kept and not result.get("name"):
            result = dict(result, name=kept)
    if _flipper_claim(result) and result["confidence"] < recon.MEDIUM and short & FLIPPER_ZERO and \
            name[:7].lower() == "flipper":
        result = _made("hacker", recon.MEDIUM, "Flipper Zero service + Flipper name; activity unverified",
                       name=result.get("name", ""))
    if _fleet(result):
        result = _nothing(result)
    confidence = result.get("confidence", recon.NONE)
    if confidence < recon.MEDIUM:
        flock = _flock_ble(mac, public, name, makers)
        if flock is not None:
            return _made(FLOCK, recon.MEDIUM, flock[0], flock[1], result.get("name", ""))
    if confidence < recon.STRONG:
        toy = adult.match(name, wide, makers, short)
        if toy is not None and toy[1] > confidence:
            return _made(adult.CATEGORY, toy[1], toy[2], toy[0], result.get("name", ""))
    return result


def classify_wifi(address, ssid="", frame=None, hopping=False):
    """recon.classify_wifi, with the rules above. A frame from Deep scan is graded by the engine alone, less the
    two corrections."""
    engine = _ENGINE["wifi"]
    result = engine(address, ssid, frame, hopping)
    if _fleet(result):
        return dict(NOTHING)
    busy = result.get("evidence", "").startswith("Flipper Devices OUI")
    if frame is not None:
        return dict(NOTHING) if busy else result
    if not busy and (ssid or "")[:6] not in ("Flock-", "FLOCK-"):
        return result                                   # nearly every network: nothing more to look at
    mac = recon.parse_mac(address) if isinstance(address, str) else address
    if mac is None:
        return result
    if busy:
        # Graded again by its name alone: an address with the local bit set takes no maker's hint.
        result = engine(bytes((mac[0] | 2,)) + bytes(mac[1:6]), ssid)
    net = _flock_net(mac, ssid)
    if net is not None:
        confidence, evidence = net
        if confidence >= recon.MEDIUM:
            if confidence >= result.get("confidence", recon.NONE):
                return _made(FLOCK, confidence, evidence, "Flock Safety")
        elif result.get("category") == FLOCK and result["confidence"] == recon.LOW:
            return dict(result, evidence=evidence)
    return result


def ble_hint(item):
    """drive_watch.ble_hint, and the adult kind: whether a wardrive should grade this sighting at all."""
    found = _ENGINE["hint"](item)
    if found is None and adult.heard(item):
        return adult.CATEGORY
    return found


def register():
    """The adult kind in the engine's tables, and the false hints out of its quick look-ups. Safe to call again."""
    from . import sounds
    kind = adult.CATEGORY
    recon.CATEGORY_LABELS.setdefault(kind, adult.LABEL)
    recon.CATEGORY_SHORT.setdefault(kind, adult.SHORT)
    recon.CATEGORIES = tuple(recon.CATEGORY_LABELS)
    recon.PRIORITY.setdefault(kind, ADULT_PRIORITY)
    recon._FAMILY_CATEGORY.setdefault(adult.FAMILY, kind)
    drive_watch.LABELS.setdefault(kind, adult.LABEL)
    drive_watch.SHORT.setdefault(kind, adult.SHORT)
    drive_watch.NAMES.setdefault(kind, ADULT_NAMES)
    drive_watch.FLOOD_NAMES.setdefault(kind, ADULT_NAMES)
    drive_watch.PRIORITY.setdefault(kind, ADULT_PRIORITY)
    drive_watch.DEFAULT_TONES[kind] = sounds.OOLALA if sounds.OOLALA in drive_watch.tones.TONES else "blip"
    if kind not in drive_watch.TYPES:
        drive_watch.TYPES = tuple(drive_watch.TYPES) + (kind,)
    for prefix in FLEET_BLOCKS + (BUSY_BAR_BLOCK,):
        drive_watch._OUI_HINT.pop(prefix, None)
    drive_watch._UUID16_HINT.pop(BUSY_BAR_SERVICE, None)
    drive_watch._CID_HINT.pop(BUSY_BAR_COMPANY, None)
    # A Biscuit is its service and its name, and the name hints already. The service alone is the one every
    # ESP32 example sketch ships with: grading each of those is work for nothing.
    drive_watch._UUID128_HINT.pop(drive_watch._uuid_text(recon._BISCUIT), None)


def apply():
    """Put the rules above into the engine. Safe to call more than once."""
    register()
    if recon.classify_ble is classify_ble:
        return
    _ENGINE.update(ble=recon.classify_ble, wifi=recon.classify_wifi, hint=drive_watch.ble_hint)
    recon.classify_ble, recon.classify_wifi = classify_ble, classify_wifi
    drive_watch.ble_hint = ble_hint
