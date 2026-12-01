"""18+: adult toys (Lovense and some thirty other makers), told only from what they broadcast by themselves.

Nothing is connected to and nothing is asked: a toy that is switched on and not paired with its app advertises a
name, and some a service or a maker's mark, and that is all this reads. Every rule here is one where the string
carries the maker's own prefix or trademark, or says outright what the product is; bare words many gadgets use
(Sync, Nova, Wand, Pearl, Launch), four-letter factory codes, chip makers' company numbers and stock serial
services are left out on purpose, because they would flag things that are not toys. The identifiers come from the
device list of the open buttplug.io project (BSD-3-Clause, config 5.57), each checked for whether it is seen
before a connection; none of its code is used.

Names are compared exactly as broadcast: upper and lower case, padding spaces and all. Nothing here costs more
than a look-up, so it runs on every Bluetooth sighting of a wardrive without slowing it.
"""

from quartermaster import recon

FAMILY, CATEGORY, LABEL, SHORT = "Adult", "adult", "18+", "18+"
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
    "KEON2": "Kiiroo", "Virtual Blowbot": "Kiiroo",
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


def match(name="", uuids=(), manufacturer=None):
    """(maker, confidence, evidence) for an adult toy, or None. name is the broadcast name untouched, uuids the
    advertised services as 36 character strings, manufacturer {company number: bytes}."""
    for uuid in uuids or ():
        if isinstance(uuid, str) and len(uuid) == 36 and uuid.lower().endswith(LOVENSE_SERVICE_TAIL):
            model = _service_lovense(uuid.lower())
            return (LOVENSE + (" (%s)" % model if model else ""), recon.STRONG,
                    "Lovense's own service in the advertisement")
    if manufacturer:
        data = manufacturer.get(SVAKOM_COMPANY)
        if data is not None and SVAKOM_DATA in bytes(data):
            return ("Svakom", recon.STRONG, "Svakom's own mark in the advertisement")
    if not name or name[0] not in _FIRST:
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
