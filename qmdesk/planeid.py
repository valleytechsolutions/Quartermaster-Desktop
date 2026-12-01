"""What an aircraft is, from what it sends: its airline from the callsign, its kind from the ADS-B emitter category,
the country its address was given by, and for a US aircraft its N-number, worked out from the address itself.

No lookup service and no database: everything here comes from published allocation rules (ICAO Annex 10 address
blocks, the FAA's N-number to address mapping, DO-260 emitter categories) and a short list of airline codes. It
works with no signal. No Qt here."""

# ADS-B emitter categories (DO-260B). A0, B0, C0 and D* say nothing.
CATEGORIES = {
    "A1": ("Light aircraft", "light"), "A2": ("Small aircraft", "small"), "A3": ("Airliner", "large"),
    "A4": ("Large jet (757 class)", "large"), "A5": ("Heavy jet", "heavy"), "A6": ("High performance jet", "fast"),
    "A7": ("Helicopter", "heli"), "B1": ("Glider", "glider"), "B2": ("Balloon or airship", "balloon"),
    "B3": ("Skydiver", "other"), "B4": ("Ultralight", "light"), "B6": ("Drone", "drone"),
    "B7": ("Spacecraft", "other"), "C1": ("Emergency vehicle", "ground"), "C2": ("Service vehicle", "ground"),
    "C3": ("Fixed obstacle", "ground"),
}

SQUAWKS = {"7500": "Hijack", "7600": "Radio failure", "7700": "Emergency"}
EMERGENCY = frozenset(SQUAWKS)

# ICAO three-letter operator codes, as they lead a callsign: UAL123 is United flight 123.
AIRLINES = {
    # United States
    "AAL": "American", "DAL": "Delta", "UAL": "United", "SWA": "Southwest", "ASA": "Alaska", "JBU": "JetBlue",
    "NKS": "Spirit", "FFT": "Frontier", "HAL": "Hawaiian", "AAY": "Allegiant", "SCX": "Sun Country",
    "MXY": "Breeze", "VXP": "Avelo", "SKW": "SkyWest", "ENY": "Envoy", "RPA": "Republic", "EDV": "Endeavor",
    "JIA": "PSA", "ASH": "Mesa", "GJS": "GoJet", "CPZ": "Compass", "QXE": "Horizon", "PDT": "Piedmont",
    "KAP": "Cape Air", "EJA": "NetJets", "LXJ": "Flexjet",
    # Cargo
    "FDX": "FedEx", "UPS": "UPS", "GTI": "Atlas Air", "ABX": "ABX Air", "CKS": "Kalitta", "PAC": "Polar Air Cargo",
    "CLX": "Cargolux", "GEC": "Lufthansa Cargo", "BOX": "AeroLogic", "NCA": "Nippon Cargo",
    # Canada and Latin America
    "ACA": "Air Canada", "WJA": "WestJet", "JZA": "Jazz", "TSC": "Air Transat", "POE": "Porter",
    "AMX": "Aeromexico", "VOI": "Volaris", "VIV": "Viva Aerobus", "AVA": "Avianca", "CMP": "Copa",
    "LAN": "LATAM", "TAM": "LATAM Brasil", "GLO": "Gol", "AZU": "Azul",
    # Europe
    "BAW": "British Airways", "VIR": "Virgin Atlantic", "EZY": "easyJet", "RYR": "Ryanair", "DLH": "Lufthansa",
    "AFR": "Air France", "KLM": "KLM", "IBE": "Iberia", "SWR": "Swiss", "AUA": "Austrian", "SAS": "SAS",
    "FIN": "Finnair", "TAP": "TAP Air Portugal", "THY": "Turkish Airlines", "EIN": "Aer Lingus", "WZZ": "Wizz Air",
    "EWG": "Eurowings", "NAX": "Norwegian", "ICE": "Icelandair", "LOT": "LOT Polish", "BEL": "Brussels Airlines",
    "VLG": "Vueling", "TRA": "Transavia", "CFG": "Condor", "ITY": "ITA Airways",
    # Middle East, Africa, Asia and the Pacific
    "UAE": "Emirates", "QTR": "Qatar Airways", "ETD": "Etihad", "ELY": "El Al", "ETH": "Ethiopian",
    "SAA": "South African", "AIC": "Air India", "IGO": "IndiGo", "SIA": "Singapore Airlines",
    "CPA": "Cathay Pacific", "JAL": "Japan Airlines", "ANA": "All Nippon", "KAL": "Korean Air", "AAR": "Asiana",
    "CCA": "Air China", "CES": "China Eastern", "CSN": "China Southern", "EVA": "EVA Air", "CAL": "China Airlines",
    "PAL": "Philippine Airlines", "MAS": "Malaysia Airlines", "THA": "Thai Airways", "GIA": "Garuda Indonesia",
    "QFA": "Qantas", "ANZ": "Air New Zealand", "VOZ": "Virgin Australia",
    # Military and government callsigns heard every day
    "RCH": "US Air Force (Reach)", "CNV": "US Navy (Convoy)", "PAT": "US Army (Patriot)",
}
MILITARY_CALLSIGNS = frozenset({"RCH", "CNV", "PAT"})     # kept: the airline list above names them too

# ICAO 24-bit address blocks given to each state (Annex 10, Volume III). (first, last, country).
BLOCKS = (
    (0x008000, 0x00FFFF, "South Africa"), (0x010000, 0x017FFF, "Egypt"), (0x06A000, 0x06AFFF, "Qatar"),
    (0x0AC000, 0x0ACFFF, "Colombia"), (0x0D0000, 0x0D7FFF, "Mexico"), (0x150000, 0x17FFFF, "Russia"),
    (0x300000, 0x33FFFF, "Italy"), (0x340000, 0x37FFFF, "Spain"), (0x380000, 0x3BFFFF, "France"),
    (0x3C0000, 0x3FFFFF, "Germany"), (0x400000, 0x43FFFF, "United Kingdom"), (0x440000, 0x447FFF, "Austria"),
    (0x448000, 0x44FFFF, "Belgium"), (0x458000, 0x45FFFF, "Denmark"), (0x460000, 0x467FFF, "Finland"),
    (0x468000, 0x46FFFF, "Greece"), (0x470000, 0x477FFF, "Hungary"), (0x478000, 0x47FFFF, "Norway"),
    (0x480000, 0x487FFF, "Netherlands"), (0x488000, 0x48FFFF, "Poland"), (0x490000, 0x497FFF, "Portugal"),
    (0x498000, 0x49FFFF, "Czechia"), (0x4A0000, 0x4A7FFF, "Romania"), (0x4A8000, 0x4AFFFF, "Sweden"),
    (0x4B0000, 0x4B7FFF, "Switzerland"), (0x4B8000, 0x4BFFFF, "Turkey"), (0x4CA000, 0x4CAFFF, "Ireland"),
    (0x4CC000, 0x4CCFFF, "Iceland"), (0x508000, 0x50FFFF, "Ukraine"), (0x710000, 0x717FFF, "Saudi Arabia"),
    (0x718000, 0x71FFFF, "South Korea"), (0x738000, 0x73FFFF, "Israel"), (0x750000, 0x757FFF, "Malaysia"),
    (0x758000, 0x75FFFF, "Philippines"), (0x760000, 0x767FFF, "Pakistan"), (0x768000, 0x76FFFF, "Singapore"),
    (0x780000, 0x7BFFFF, "China"), (0x7C0000, 0x7FFFFF, "Australia"), (0x800000, 0x83FFFF, "India"),
    (0x840000, 0x87FFFF, "Japan"), (0x880000, 0x887FFF, "Thailand"), (0x888000, 0x88FFFF, "Vietnam"),
    (0x896000, 0x896FFF, "United Arab Emirates"), (0x899000, 0x899FFF, "Taiwan"), (0x8A0000, 0x8A7FFF, "Indonesia"),
    (0xA00000, 0xAFFFFF, "United States"), (0xC00000, 0xC3FFFF, "Canada"), (0xC80000, 0xC87FFF, "New Zealand"),
    (0xE00000, 0xE3FFFF, "Argentina"), (0xE40000, 0xE7FFFF, "Brazil"), (0xE80000, 0xE80FFF, "Chile"),
)
# Address blocks states keep for their military and other state aircraft. The US one starts above the last civil
# N-number; the others are the ranges plane spotters and receiver software commonly use. (first, last, words)
MILITARY_BLOCKS = (
    (0xADF7C8, 0xAFFFFF, "US military or government"), (0x43C000, 0x43CFFF, "UK military"),
    (0x3AA000, 0x3AFFFF, "French military"), (0x3B7000, 0x3BFFFF, "French military"),
    (0x3EA000, 0x3EBFFF, "German military"), (0x3F4000, 0x3FBFFF, "German military"),
    (0x33FF00, 0x33FFFF, "Italian military"), (0x444000, 0x446FFF, "Austrian military"),
    (0x44F000, 0x44FFFF, "Belgian military"), (0x457000, 0x457FFF, "Bulgarian military"),
    (0x45F400, 0x45F4FF, "Danish military"), (0x468000, 0x4683FF, "Greek military"),
    (0x473C00, 0x473C0F, "Hungarian military"), (0x478100, 0x4781FF, "Norwegian military"),
    (0x480000, 0x480FFF, "Dutch military"), (0x48D800, 0x48D87F, "Polish military"),
    (0x497C00, 0x497CFF, "Portuguese military"), (0x498420, 0x49842F, "Czech military"),
    (0x4B7000, 0x4B7FFF, "Swiss military"), (0x4B8200, 0x4B82FF, "Turkish military"),
    (0x010070, 0x01008F, "Egyptian military"), (0x7CF800, 0x7CFAFF, "Australian military"),
    (0x800200, 0x8002FF, "Indian military"), (0xC20000, 0xC3FFFF, "Canadian military"),
    (0xE40000, 0xE41FFF, "Brazilian military"),
)

# Callsigns that only state aircraft fly under: three-letter ICAO designators (RCH123) and the spoken words some
# units file as their callsign (SPAR19, PEDRO66).
MILITARY_PREFIXES = {
    "RCH": "US Air Force (Reach)", "CNV": "US Navy (Convoy)", "PAT": "US Army (Patriot)",
    "SAM": "US Air Force (Special Air Mission)", "CFC": "Canadian Forces", "RRR": "Royal Air Force (Ascot)",
    "GAF": "German Air Force", "CTM": "French Air Force (Cotam)", "FAF": "French Air Force",
    "IAM": "Italian Air Force", "BAF": "Belgian Air Force", "NAF": "Netherlands Air Force",
    "HAF": "Hellenic Air Force", "PLF": "Polish Air Force", "SVF": "Swedish Air Force",
    "NOW": "Royal Norwegian Air Force", "SUI": "Swiss Air Force", "AME": "Spanish Air Force",
    "ASY": "Royal Australian Air Force", "KIW": "Royal New Zealand Air Force", "MMF": "NATO tanker (MMF)",
}
MILITARY_WORDS = {
    "REACH": "US Air Force (Reach)", "SPAR": "US Air Force VIP (Spar)", "EVAC": "US military medevac",
    "PEDRO": "US Air Force rescue (Pedro)", "KING": "US Air Force rescue (King)", "NAVY": "US Navy",
    "ARMY": "US Army", "NATO": "NATO", "TEAL": "US Air Force Hurricane Hunters (Teal)", "DUKE": "US military (Duke)",
    "TOPCAT": "US Navy (Topcat)", "ASCOT": "Royal Air Force (Ascot)",
}
# ICAO type designators only military aircraft carry.
MILITARY_TYPES = frozenset((
    "C17", "C5", "C5M", "C130", "C30J", "C27J", "A400", "K35R", "K35E", "KC46", "K46", "R135", "E3TF", "E3CF", "E6",
    "E8", "E2", "C2", "P8", "P3", "B52", "B1", "B2", "F15", "F16", "F18", "F18S", "F22", "F35", "A10", "U2", "T38",
    "T6", "H60", "H47", "H64", "H53", "H53S", "V22", "EUFI", "TOR", "GLHK", "Q4", "MQ9", "RFAL", "M2KC", "TEX2",
))

# The FAA's N-number to address mapping: N1 is A00001, N99999 is ADF7C7, in this order.
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"          # no I and no O
_DIGITS = "0123456789"
_SUFFIX = 1 + len(_LETTERS) * (1 + len(_LETTERS))           # "", A, AA..AZ, B, BA..: 601
_BUCKET4 = 1 + len(_LETTERS) + len(_DIGITS)                # the last place: nothing, a letter or a digit
_BUCKET3 = len(_DIGITS) * _BUCKET4 + _SUFFIX
_BUCKET2 = len(_DIGITS) * _BUCKET3 + _SUFFIX
_BUCKET1 = len(_DIGITS) * _BUCKET2 + _SUFFIX
_FIRST_N, _LAST_N = 0xA00001, 0xA00001 + 9 * _BUCKET1 - 1


def _address(code):
    try:
        value = int(str(code), 16)
    except (TypeError, ValueError):
        return None
    return value if 0 <= value <= 0xFFFFFF else None


def _suffix(offset):
    if offset == 0:
        return ""
    first, rest = divmod(offset - 1, len(_LETTERS) + 1)
    return _LETTERS[first] + (_LETTERS[rest - 1] if rest else "")


def n_number(code):
    """The US registration an address belongs to, as N12345 or N1AB, or "" when it is not a US civil one."""
    value = _address(code)
    if value is None or not _FIRST_N <= value <= _LAST_N:
        return ""
    rest = value - _FIRST_N
    first, rest = divmod(rest, _BUCKET1)
    out = "N%d" % (first + 1)
    for bucket in (_BUCKET2, _BUCKET3):
        if rest < _SUFFIX:
            return out + _suffix(rest)
        digit, rest = divmod(rest - _SUFFIX, bucket)
        out += str(digit)
    if rest < _SUFFIX:
        return out + _suffix(rest)
    digit, rest = divmod(rest - _SUFFIX, _BUCKET4)
    out += str(digit)
    return out + ((_LETTERS + _DIGITS)[rest - 1] if rest else "")


def country(code):
    value = _address(code)
    if value is None:
        return ""
    for first, last, name in BLOCKS:
        if first <= value <= last:
            return name
    return ""


def military(code, callsign="", type_code=""):
    """"US military or government" and the like when the address, the callsign or the type says so, else ""."""
    return military_why(code, callsign, type_code)[0]


def military_why(code, callsign="", type_code=""):
    """(words, how it is known) for a military or state aircraft, else ("", ""). The callsign says the most, then the
    address block, then the type."""
    text = (callsign or "").strip().upper()
    prefix = text[:3]
    if prefix in MILITARY_PREFIXES and len(text) > 3 and text[3:4].isdigit():
        return MILITARY_PREFIXES[prefix], "callsign %s" % text
    letters = text.rstrip("0123456789")
    if letters in MILITARY_WORDS and len(letters) < len(text):
        return MILITARY_WORDS[letters], "callsign %s" % text
    value = _address(code)
    if value is not None:
        for first, last, name in MILITARY_BLOCKS:
            if first <= value <= last:
                return name, "address %06X is in a military block" % value
    kind = (type_code or "").strip().upper()
    if kind in MILITARY_TYPES:
        return "Military", "type %s is military only" % kind
    return "", ""


def airline(callsign):
    """The operator a callsign names, as UAL1234 names United, or "" for a registration or an unknown code."""
    text = (callsign or "").strip().upper()
    if len(text) < 4 or not text[:3].isalpha() or not text[3].isdigit():
        return ""
    return AIRLINES.get(text[:3], "")


def category(code):
    """(words, family) for an emitter category such as "A3", or ("", "") when it says nothing."""
    return CATEGORIES.get((code or "").strip().upper(), ("", ""))


def model_words(desc):
    """"BOEING 737-800" as "Boeing 737-800": the lists shout."""
    words = []
    for word in (desc or "").split():
        if word.isupper() and word.isalpha() and len(word) > 3:
            word = word.capitalize()
        words.append(word)
    return " ".join(words)


def describe(hex_code, callsign="", category_code="", squawk="", record=None):
    """Everything known of one aircraft, for a label, a tool tip or a row. record: what the aircraft list
    (acdb.py) says of it, when there is one.

    Returns a dict: name (callsign, else registration, else the address), callsign, registration, operator,
    model (the exact type, from the list: "Boeing 737-800"), type_code ("B738"), owner, year, kind (the class it
    sends: "Airliner"), family (light, small, large, heavy, fast, heli, glider, balloon, drone, ground, other or ""),
    what (model, else kind), country, military (words or ""), emergency (words or "") and line, one short line of
    the most useful of these."""
    record = record or {}
    callsign = (callsign or "").strip().upper()
    code = (hex_code or "").strip().lower()
    registration = (record.get("reg") or "").strip().upper() or n_number(code)
    if not registration and callsign[:1] == "N" and len(callsign) >= 2 and callsign[1].isdigit():
        registration = callsign
    operator = airline(callsign)
    kind, family = category(category_code)
    model = model_words(record.get("desc"))
    type_code = (record.get("type") or "").strip().upper()
    forces, why = military_why(code, callsign, type_code)
    if not forces and record.get("military"):
        forces, why = "Military", "the aircraft list marks it military"
    if forces and operator and callsign[:3] in MILITARY_PREFIXES:
        operator = ""                         # "US Air Force (Reach)" is already said
    emergency = SQUAWKS.get((squawk or "").strip(), "")
    what = model or (type_code if type_code else "") or kind
    parts = [p for p in (emergency.upper() if emergency else "", forces, operator, what) if p]
    if registration and registration != callsign:
        parts.append(registration)
    name = callsign or registration or code.upper()
    return {"name": name, "callsign": callsign, "registration": registration, "operator": operator, "kind": kind,
            "model": model, "type_code": type_code, "owner": (record.get("owner") or "").strip(),
            "year": record.get("year") or "", "what": what, "family": family, "country": country(code),
            "military": forces, "military_why": why, "emergency": emergency, "squawk_words": squawk_words(squawk),
            "line": "  ·  ".join(parts)}


# Squawk codes with a meaning of their own, for the details of a plane. The emergency codes are worldwide; the
# others are the ones most often heard over the US and Europe.
SQUAWK_WORDS = dict(SQUAWKS, **{
    "1200": "VFR (US)", "7000": "VFR (Europe)", "2000": "Entering from an area without radar",
    "1277": "Search and rescue (US)", "7400": "Lost link (drone)", "7777": "Military intercept (US)",
    "0000": "No code set", "1202": "Glider (US)", "4000": "Military training route (US)", "7001": "Low level (UK)",
})


def squawk_words(squawk):
    return SQUAWK_WORDS.get((squawk or "").strip(), "")
