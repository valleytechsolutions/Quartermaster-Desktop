"""ADULT DEVICE: adult toys (Lovense, We-Vibe, Satisfyer and some thirty other makers), and the remotes that drive
the cheap broadcast-controlled ones, told only from what they broadcast by themselves. Off until it is switched on in
Settings, in Recon and in wardrive alerts alike.

Nothing is connected to and nothing is asked: a toy that is switched on and not paired with its app advertises a
name, and some a service or a maker's mark, and that is all this reads. Every rule here is one where the string
carries the maker's own prefix or trademark, or says outright what the product is; bare words many gadgets use
(Sync, Nova, Wand, Pearl, Launch), four-letter factory codes, chip makers' company numbers and stock serial
services are left out on purpose, because they would flag things that are not toys. The identifiers come from the
device list of the open buttplug.io project (BSD-3-Clause, config 5.57), each checked for whether it is seen
before a connection; none of its code is used. The We-Vibe and Satisfyer services, the Lovense "LOVE-" names and the
name-plus-serial-service rule follow the Dragon Detector firmware's adult mode (its docs/ADULT-MODE.md). The broadcast
remote's 8-byte mark is the one written in the open Mayhem firmware's adult toys controller, read only as a fact:
Mayhem sends it, this app only hears it.

Names are compared exactly as broadcast: upper and lower case, padding spaces and all. Nothing here costs more
than a look-up, so it runs on every Bluetooth sighting of a wardrive without slowing it.
"""

from quartermaster import recon

FAMILY, CATEGORY, LABEL, SHORT = "Adult", "adult", "ADULT DEVICE", "ADULT"
NAMES = "Adult devices"
LOVENSE = "Lovense or compatible"
# Every Lovense toy carries a service from the maker's own family: the last 80 bits are theirs alone, and it stays
# when the owner renames the toy in the app.
LOVENSE_SERVICE_TAIL = "-4bd4-bbd5-a6920e4c5653"
LOVENSE_PREFIX = "LVS-"
# The letters in an old name (LVS-Z001) or at the start of the service, for the model shown. Only a label.
LOVENSE_MODELS = {
    "B": "Max", "P": "Edge", "A": "Nora", "C": "Nora", "CB": "Velvo", "L": "Ambi", "S": "Lush", "AN": "Lush Anal",
    "Z": "Hush", "ZA": "Synth", "W": "Domi", "O": "Osci", "V": "Mission", "CA": "Mission 2", "X": "Ferri",
    "R": "Diamo", "F": "Sex Machine", "FS": "Mini Sex Machine", "J": "Dolce", "OC": "Osci 3", "ED": "Gush",
    "EZ": "Gush 2", "EB": "Hyphy", "T": "Calor", "EI": "Flexer", "N": "Gemini", "EA": "Gravity", "Q": "Tenera",
    "EL": "Ridge", "U": "Lapis", "SD": "Vulse", "H": "Solace", "BA": "Solace Pro", "WD": "Spinel", "QB": "Fizz"}
# One Svakom model says who it is in its maker's data: twelve exact bytes that begin "SVA". The company number
# they are filed under belongs to someone else, so it means nothing without them.
SVAKOM_COMPANY, SVAKOM_DATA = 0x0027, bytes.fromhex("53 56 41 01 0B 12 01 33 44 55 CA 08")
# Services a toy advertises before it is connected to, each its maker's own (buttplug.io's protocol notes, and the
# Dragon Detector firmware's adult mode). We-Vibe's sits on TI's custom base, so all 128 bits are compared.
WEVIBE_SERVICE = "f000bb03-0451-4000-b000-000000000000"
SATISFYER_SERVICE = "51361500-c5e7-47c7-8a6e-47ebc99d80e8"
SERVICES = {WEVIBE_SERVICE: "We-Vibe", SATISFYER_SERVICE: "Satisfyer"}
# A second Lovense name family ("LOVE-" and letters or digits). Alone it means nothing. With a serial service beside
# it (0xFFF0 or Nordic UART), as those toys send, it is medium evidence.
LOVE_PREFIX = "LOVE-"
SERIAL_SERVICE16 = 0xfff0
NORDIC_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
# Cheap "Love Spouse" style toys have no connection at all: the phone app (or a remote, or a hacking tool) broadcasts
# each command in maker data under company 0x00FF, and every toy in range obeys. The eight bytes after the company
# number never change; three more say which mode. Hearing it means a toy nearby is being driven right now.
REMOTE_COMPANY = 0x00ff
REMOTE_MARK = bytes.fromhex("6D B6 43 CE 97 FE 42 7C")
REMOTE = "Love Spouse-style remote"

_HISMITH = "Hismith or compatible"
EXACT = {
    "HISMITH": _HISMITH, "Wildolo": _HISMITH, "\x07HISMITH": _HISMITH, "Auxfun-Box": _HISMITH, "Sinloli": _HISMITH,
    "Sinloli-Sherry": _HISMITH, "HISMITH S1": _HISMITH, "HISMITH S2": _HISMITH, "HISMITH S3": _HISMITH,
    "Sinloli Cosima": _HISMITH, "Sinloli-Ethel": _HISMITH, "Sinloli Aston": _HISMITH, "Hismith Piupiu": _HISMITH,
    "The Handy": "The Handy",
    "OhMiBod 4.0": "OhMiBod", "OhMiBod LUMEN": "OhMiBod", "OhMiBod NEX2": "OhMiBod", "OhMiBod NEX3": "OhMiBod",
    "OhMiBod ESCA": "OhMiBod", "OhMiBod Foxy": "OhMiBod", "OhMiBod Chill Panty Vibe": "OhMiBod",
    "OhMiBod Sphinx": "OhMiBod",
    "We-Vibe Rocketman": "Kiiroo", "Keon R2": "Kiiroo", "KEON WIFI": "Kiiroo", "Keon Wifi": "Kiiroo",
    "Virtual Blowbot": "Kiiroo",
    "IdaWave": "LELO", "Ida Wave": "LELO", "TianiHarmony": "LELO", "Tiani Harmony": "LELO", "Tiani Twist": "LELO",
    "SONA3 Cruise": "LELO", "F1SV3": "LELO", "F1SV2A": "LELO", "F1SV2X": "LELO",
    "PROSTATE VIBE": "Lovehoney", "KNICKER VIBE": "Lovehoney", "LOVE EGG": "Lovehoney",
    # Two MysteryVibe names are padded to twelve characters on the air; a Bluetooth stack may trim them.
    "MV Crescendo": "MysteryVibe", "MV Tenuto   ": "MysteryVibe", "MV Poco     ": "MysteryVibe",
    "MV Tenuto": "MysteryVibe", "MV Poco": "MysteryVibe",
    "VorzePiston": "Vorze", "Vibratissimo": "Vibratissimo",
    "ZALO-Queen": "ZALO", "ZALO-King": "ZALO", "ZALO-Jeanne": "ZALO", "Je Joue": "Je Joue",
    "Picobong Male Toy": "PicoBong", "Picobong Egg": "PicoBong", "Picobong Ring": "PicoBong",
    "Picobong Butt Plug": "PicoBong", "MonsterPub": "Sistalk", "TracyDog": "Tracy's Dog", "SayberX": "SayberX",
    "TRYFUN-ONE": "TryFun", "Youcups": "Youcups", "REALOV_VIBE": "Realov", "Love_Nuts": "Love Nuts",
    "Pink_Punch": "Pink Punch", "PinkPunch_Peachu": "Pink Punch", "PinkPunch_DreamBunny": "Pink Punch",
    "PinkPunch_Peacaron": "Pink Punch", "sakuraneko-01": "Sakuraneko", "sakuraneko-02": "Sakuraneko",
    "sakuraneko-03": "Sakuraneko", "sakuraneko-04": "Sakuraneko", "Meese-V389": "Meese", "Meese-cd": "Meese",
    "Clara_Vibio": "Vibio", "Dodson_Vibio": "Vibio", "Elle_Vibio": "Vibio", "Frida_Vibio": "Vibio",
    "Rivera_Vibio": "Vibio", "JOYHUB-ROSELLA2": "JoyHub", "Twerking Butt": "Twerking Butt",
    "TwerkingButt": "Twerking Butt", "Sex toys": "ManNuo", "Sex Toys": "ManNuo"}
PREFIXES = (
    ("Eropair ", _HISMITH), ("OHD_hw0_", "The Handy"), ("OHD_hw1_", "The Handy"), ("OHD_hw2_", "The Handy"),
    ("OHD_hw3_", "The Handy"), ("OHD_hw4_", "The Handy"), ("Smart Mini Vibe", "Magic Motion"),
    ("NobraControl", "Nobra"), ("Nobra Control", "Nobra"), ("Utimi", "Utimi"), ("XXD-Lush", "XiuXiuDa"))
_STARTS = tuple(prefix for prefix, _ in PREFIXES)
_FIRST = frozenset(name[0] for name in EXACT) | frozenset(prefix[0] for prefix in _STARTS) | {"L"}


def lovense_model(letters):
    """The model a Lovense name or service points to, or "" when the letters are not known."""
    if letters in LOVENSE_MODELS:
        return LOVENSE_MODELS[letters]
    # Newer toys spell the product out: LVS-Edge36, LVS-Gemini01.
    return letters if len(letters) >= 3 and letters[:1].isupper() and letters.isalpha() else ""


def _named_lovense(name):
    rest = name[len(LOVENSE_PREFIX):]
    letters = rest.rstrip("0123456789")
    return lovense_model(letters) if letters and letters != rest else ""


def _service_lovense(uuid):
    try:
        letters = bytes.fromhex(uuid[:4]).decode("ascii").rstrip("0")
    except (ValueError, UnicodeDecodeError):
        return ""
    return LOVENSE_MODELS.get(letters, "")


_BASE_TAIL = "-0000-1000-8000-00805f9b34fb"


def _serial_service(uuids, short):
    if SERIAL_SERVICE16 in (short or ()):
        return True
    for uuid in uuids or ():
        if isinstance(uuid, str):
            uuid = uuid.lower()
            if uuid == NORDIC_UART or (len(uuid) == 36 and uuid.endswith(_BASE_TAIL) and uuid[4:8] == "fff0"):
                return True
    return False


def _love_name(name):
    rest = name[len(LOVE_PREFIX):]
    return name.startswith(LOVE_PREFIX) and rest.isascii() and rest.isalnum()


def match(name="", uuids=(), manufacturer=None, short=()):
    """(maker, confidence, evidence) for an adult toy, or None. name is the broadcast name untouched, uuids the
    advertised services as 36 character strings, manufacturer {company number: bytes}, short the 16-bit services."""
    for uuid in uuids or ():
        if not isinstance(uuid, str) or len(uuid) != 36:
            continue
        uuid = uuid.lower()
        if uuid.endswith(LOVENSE_SERVICE_TAIL):
            model = _service_lovense(uuid)
            return (LOVENSE + (" (%s)" % model if model else ""), recon.STRONG,
                    "Lovense's own service in the advertisement")
        if uuid in SERVICES:
            return (SERVICES[uuid], recon.MEDIUM, "%s's own service in the advertisement; model, use and owner "
                                                  "unknown" % SERVICES[uuid])
    if manufacturer:
        data = manufacturer.get(SVAKOM_COMPANY)
        if data is not None and SVAKOM_DATA in bytes(data):
            return ("Svakom", recon.STRONG, "Svakom's own mark in the advertisement")
        data = manufacturer.get(REMOTE_COMPANY)
        if data is not None and bytes(data[:len(REMOTE_MARK)]) == REMOTE_MARK and len(data) >= len(REMOTE_MARK) + 3:
            return (REMOTE, recon.STRONG, "a broadcast toy command: a toy nearby is being driven right now; the "
                                          "sender may be a phone, a remote or a hacking tool")
    if not name or name[0] not in _FIRST:
        return None
    if _love_name(name):
        # Alone, a LOVE- name is too common a word to call anything (Dragon Detector keeps it as a quiet weak
        # candidate; here, where a weak find can still sound in Recon, it says nothing).
        if _serial_service(uuids, short):
            return (LOVENSE, recon.MEDIUM, "Lovense-style LOVE- name + serial service; a name can be copied")
        return None
    if name.startswith(LOVENSE_PREFIX) and len(name) > len(LOVENSE_PREFIX):
        model = _named_lovense(name)
        return (LOVENSE + (" (%s)" % model if model else ""), recon.MEDIUM,
                "Lovense name prefix; a name can be copied or changed")
    maker = EXACT.get(name)
    if maker is None and name.startswith(_STARTS):
        maker = next(found for prefix, found in PREFIXES if name.startswith(prefix))
    if maker is None:
        return None
    return (maker, recon.MEDIUM, "the maker's own product name; a name can be copied or changed")


def heard(item):
    """Whether one Bluetooth sighting of a scan ({"name", "uuids", "manufacturer"}) may be an adult toy: the quick
    look a wardrive gives every sighting before any of them is graded."""
    return match(item.get("name") or "", item.get("uuids"), item.get("manufacturer")) is not None
