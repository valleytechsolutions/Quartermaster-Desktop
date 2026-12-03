"""LoRaPipe: raw LoRa capture from a USB radio, the way Kismet's lorapipe source does it. No Qt here.

A LoRaPipe radio is a LoRa board (Heltec, RAK, T-Beam, Station G2, any that runs Meshtastic or MeshCore) flashed with
LoRaPipe, krak3n77's sniffer firmware built on MeshCore's radio code. Over USB it takes a few text commands and prints
every frame it demodulates as `<clock>,RXLOG,<rssi>,<snr>,<hex>`. It hears one frequency, bandwidth, spreading factor
and sync word at a time, so the channel plan below says where to listen and the radio hops between them.

The channel plan is Kismet's: every Meshtastic modem preset at its default slot in each region, worked out the way
Meshtastic's firmware does (RadioInterface.cpp: the djb2 hash of the preset's name picks a slot, rounded slot count),
then the MeshCore apps' regional presets. Channel names are Kismet's (`meshtastic-US-LONG_FAST`, `meshcore-US-NARROW`),
not case sensitive, underscores ignored, and raw settings work the same way (`906.875-250-11-5-2b`,
`meshcore-910.525-62.5-7-5`). The default slots are checked against the firmware's own in tests/test_lorapipe.py.

Listening only: the commands sent are `ver`, `rxlog on|off` and `tempradio` (receive settings that lapse by themselves
after five minutes, renewed every four while listening). Nothing is ever transmitted from a LoRaPipe radio.
"""

from dataclasses import dataclass
import math
import re
import time

MESHTASTIC_SYNC, MESHCORE_SYNC = 0x2B, 0x12
MIN_DWELL, MAX_DWELL, DEFAULT_DWELL = 10, 600, 30
RENEW_SECONDS = 240.0            # tempradio settings last 5 minutes
SETTLE_SECONDS = 2.1             # the firmware applies tempradio 2 s after it answers
MODES = ("hop", "lock", "meshtastic", "meshcore")
MODE_WORDS = {"hop": "Hop every channel (like Kismet)", "lock": "Stay on one channel",
              "meshtastic": "Hop Meshtastic presets", "meshcore": "Hop MeshCore presets"}


@dataclass(frozen=True)
class Region:
    code: str
    label: str
    low: float
    high: float
    eu868: bool = False          # Meshtastic's EU_868 profile: no Turbo presets


# Meshtastic's regions (firmware src/mesh/RadioInterface.cpp RDEF), the ones Kismet can open.
REGIONS = {r.code: r for r in (
    Region("US", "US / Canada 915", 902.0, 928.0),
    Region("EU_868", "Europe 868", 869.4, 869.65, True),
    Region("EU_433", "Europe 433", 433.0, 434.0),
    Region("ANZ", "Australia / NZ 915", 915.0, 928.0),
    Region("ANZ_433", "Australia / NZ 433", 433.05, 434.79),
    Region("NZ_865", "New Zealand 865", 864.0, 868.0),
    Region("CN", "China 470", 470.0, 510.0),
    Region("JP", "Japan 920", 920.5, 923.5),
    Region("KR", "Korea 920", 920.0, 923.0),
    Region("TW", "Taiwan 920", 920.0, 925.0),
    Region("RU", "Russia 868", 868.7, 869.2),
    Region("IN", "India 865", 865.0, 867.0),
    Region("TH", "Thailand 920", 920.0, 925.0),
    Region("UA_433", "Ukraine 433", 433.0, 434.7),
    Region("UA_868", "Ukraine 868", 868.0, 868.6),
    Region("MY_433", "Malaysia 433", 433.0, 435.0),
    Region("MY_919", "Malaysia 919", 919.0, 924.0),
    Region("SG_923", "Singapore 923", 917.0, 925.0),
    Region("PH_433", "Philippines 433", 433.0, 434.7),
    Region("PH_868", "Philippines 868", 868.0, 869.4),
    Region("PH_915", "Philippines 915", 915.0, 918.0),
    Region("KZ_433", "Kazakhstan 433", 433.075, 434.775),
    Region("KZ_863", "Kazakhstan 863", 863.0, 868.0),
    Region("NP_865", "Nepal 865", 865.0, 868.0),
    Region("BR_902", "Brazil 902", 902.0, 907.5),
)}

# Meshtastic modem presets in Kismet's order: (code, name its slot is hashed from, kHz, SF, CR)
PRESETS = (("LONG_TURBO", "LongTurbo", 500, 11, 8), ("LONG_FAST", "LongFast", 250, 11, 5),
           ("LONG_SLOW", "LongSlow", 125, 12, 8), ("MEDIUM_FAST", "MediumFast", 250, 9, 5),
           ("MEDIUM_SLOW", "MediumSlow", 250, 10, 5), ("SHORT_FAST", "ShortFast", 250, 7, 5),
           ("SHORT_SLOW", "ShortSlow", 250, 8, 5), ("LONG_MODERATE", "LongMod", 125, 11, 8),
           ("SHORT_TURBO", "ShortTurbo", 500, 7, 5))
PRESET_WORDS = {"LONG_TURBO": "LongTurbo", "LONG_FAST": "LongFast", "LONG_SLOW": "LongSlow",
                "MEDIUM_FAST": "MediumFast", "MEDIUM_SLOW": "MediumSlow", "SHORT_FAST": "ShortFast",
                "SHORT_SLOW": "ShortSlow", "LONG_MODERATE": "LongModerate", "SHORT_TURBO": "ShortTurbo"}

# MeshCore's regional presets (the MeshCore apps' list, as Kismet carries it): (region, name, MHz, kHz, SF, CR, hopped).
# A preset that differs from another only in coding rate hears the same frames, so Kismet leaves it out of hopping.
MESHCORE = (
    ("US", "NARROW", 910.525, 62.5, 7, 5, True),
    ("US", "SOCAL", 927.875, 62.5, 7, 5, True),
    ("US", "COSTA_RICA", 910.525, 125, 11, 5, True),
    ("EU_868", "NARROW", 869.618, 62.5, 8, 8, True),
    ("EU_868", "SF7", 869.618, 62.5, 7, 5, True),
    ("EU_868", "CZECH", 869.432, 62.5, 7, 5, True),
    ("EU_868", "LEGACY", 869.525, 250, 11, 5, True),
    ("EU_868", "DEFAULT", 869.618, 62.5, 8, 5, False),
    ("EU_868", "PORTUGAL", 869.618, 62.5, 7, 6, False),
    ("EU_433", "LONG", 433.650, 250, 11, 5, True),
    ("EU_433", "NARROW", 433.650, 62.5, 8, 8, True),
    ("EU_433", "PORTUGAL", 433.375, 62.5, 9, 6, True),
    ("ANZ", "DEFAULT", 915.800, 250, 10, 5, True),
    ("ANZ", "NARROW", 916.575, 62.5, 7, 7, True),
    ("ANZ", "MID", 915.075, 125, 9, 5, True),
    ("ANZ", "SA_WA", 923.125, 62.5, 8, 8, True),
    ("ANZ", "NZ_NARROW", 917.375, 62.5, 7, 5, True),
    ("ANZ", "NZ_GISBORNE", 917.375, 250, 11, 5, True),
    ("ANZ", "QLD", 923.125, 62.5, 8, 5, False),
)
BANDWIDTHS = (7.8, 10.4, 15.6, 20.8, 31.25, 41.7, 62.5, 125, 250, 500)
# Country (from the time zone or GPS) to region, for the first guess only.
EU = ("GB", "DE", "FR", "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "GR", "HU", "IS", "IE", "IT", "LV",
      "LI", "LT", "LU", "MT", "NL", "NO", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH")
COUNTRY_REGION = dict({c: "EU_868" for c in EU}, US="US", CA="US", MX="US", AU="ANZ", NZ="ANZ", JP="JP", KR="KR",
                      TW="TW", IN="IN", BR="BR_902", CN="CN", RU="RU", TH="TH", UA="UA_868", MY="MY_919",
                      SG="SG_923", PH="PH_915", KZ="KZ_863", NP="NP_865")


@dataclass(frozen=True)
class Channel:
    """One set of receive settings: what the radio is tuned to while it listens."""
    id: str                      # Kismet's name, or the raw settings as given
    protocol: str                # meshtastic, meshcore, or "" for raw settings with an unknown sync word
    region: str
    label: str                   # LongFast, Narrow, 906.875 MHz...
    frequency_hz: int
    bandwidth_hz: int
    spreading_factor: int
    coding_rate: int
    sync_word: int
    hopped: bool = True

    @property
    def mhz(self):
        return self.frequency_hz / 1e6

    @property
    def khz(self):
        return self.bandwidth_hz / 1e3

    @property
    def short(self):
        return ("MT " if self.protocol == "meshtastic" else "MC " if self.protocol == "meshcore" else "") + \
            self.label

    @property
    def settings(self):
        mhz = ("%.4f" % self.mhz).rstrip("0").rstrip(".")
        return "%s MHz · %g kHz · SF%d · CR4/%d" % (mhz, self.khz, self.spreading_factor, self.coding_rate)

    @property
    def air(self):
        """What one radio hears the same frames on: coding rate travels in the LoRa header."""
        return (self.frequency_hz, self.bandwidth_hz, self.spreading_factor, self.sync_word)

    def profile(self):
        """The receive settings as a log and a PCAP keep them."""
        return {"id": self.id, "protocol": self.protocol, "frequency_hz": self.frequency_hz,
                "bandwidth_hz": self.bandwidth_hz, "spreading_factor": self.spreading_factor,
                "coding_rate": self.coding_rate, "sync_word": self.sync_word}

    def command(self):
        """LoRaPipe's tempradio: MHz, kHz, SF, CR, sync word (hex), minutes."""
        return "tempradio %.6f,%g,%d,%d,%02x,5" % (self.mhz, self.khz, self.spreading_factor, self.coding_rate,
                                                   self.sync_word)


def _djb2(text):
    value = 5381
    for byte in text.encode("ascii"):
        value = (value * 33 + byte) & 0xFFFFFFFF
    return value


def _round(x):
    return int(math.floor(x + 0.5))      # C's round(), as the firmware rounds the slot count


def slots(region, khz):
    """How many channels of this width the region has (firmware: round(span / width))."""
    return _round((region.high - region.low) / (khz / 1000.0))


def meshtastic(region_code, preset_code, slot=0):
    """A Meshtastic preset's channel: its default slot, or slot (1-based) when given."""
    region = REGIONS[region_code]
    row = next((p for p in PRESETS if p[0] == preset_code), None)
    if row is None:
        raise ValueError("unknown Meshtastic preset %s" % preset_code)
    code, name, khz, sf, cr = row
    if region.eu868 and code.endswith("TURBO"):
        raise ValueError("Turbo presets are not allowed in EU_868")
    count = slots(region, khz)
    if count < 1:
        raise ValueError("%s is too wide for %s" % (code, region_code))
    chosen = int(slot) if 0 < int(slot) <= count else 1 + _djb2(name) % count
    mhz = region.low + khz / 2000.0 + (chosen - 1) * khz / 1000.0
    ident = "meshtastic-%s-%s" % (region.code, code) + ("-S%d" % chosen if slot else "")
    return Channel(ident, "meshtastic", region.code, PRESET_WORDS[code], int(round(mhz * 1e6)), int(khz * 1000), sf,
                   cr, MESHTASTIC_SYNC)


def _meshcore(row):
    region, name, mhz, khz, sf, cr, hopped = row
    label = name.replace("_", " ").title().replace("Sf7", "SF7").replace("Sa Wa", "SA/WA").replace("Nz ", "NZ ")
    return Channel("meshcore-%s-%s" % (region, name), "meshcore", region, label, int(round(mhz * 1e6)),
                   int(khz * 1000), sf, cr, MESHCORE_SYNC, hopped)


def channels(region_code):
    """Every channel of a region, Kismet's order: Meshtastic presets, then MeshCore presets."""
    if region_code not in REGIONS:
        return []
    out = []
    for row in PRESETS:
        try:
            out.append(meshtastic(region_code, row[0]))
        except ValueError:
            continue
    out += [_meshcore(row) for row in MESHCORE if row[0] == region_code]
    return out


def _fold(text):
    return re.sub(r"[_\s]", "", text).lower()


_RAW = re.compile(r"^(?:(meshtastic|meshcore)-)?(\d{2,4}(?:\.\d+)?)-(\d{1,3}(?:\.\d+)?)-(\d{1,2})-(\d)(?:-([0-9a-f]{1,2}))?$",
                  re.I)


def parse(text, region_code=""):
    """A channel from Kismet's syntax: a channel name (any case, underscores ignored; a preset's name alone means it in
    region_code), raw settings
    frequency-bandwidth-spreading-coding-syncword, or protocol-frequency-bandwidth-spreading-coding.
    ValueError when it is none of those or outside what a LoRa radio takes."""
    text = (text or "").strip()
    folded = _fold(text)
    for code in ([region_code] if region_code in REGIONS else []) + list(REGIONS):
        for channel in channels(code):
            if _fold(channel.id) == folded:
                return channel
    if region_code in REGIONS:
        # A preset's name alone ("LongFast", "long_fast", "meshcore-narrow") means it in your region.
        for channel in channels(region_code):
            protocol, _, rest = channel.id.partition("-")
            name = _fold(rest.partition("-")[2])
            if folded in (name, _fold(protocol) + name, _fold(channel.label)):
                return channel
    match = _RAW.match(text)
    if not match:
        raise ValueError("Not a channel name or radio settings: %s" % text)
    protocol, mhz, khz, sf, cr, sync = match.groups()
    protocol = (protocol or "").lower()
    if sync is None and not protocol:
        raise ValueError("Raw settings need a sync word: frequency-bandwidth-spreading-coding-sync")
    sync_word = int(sync, 16) if sync is not None else (MESHTASTIC_SYNC if protocol == "meshtastic" else MESHCORE_SYNC)
    if not protocol:
        protocol = {MESHTASTIC_SYNC: "meshtastic", MESHCORE_SYNC: "meshcore"}.get(sync_word, "")
    mhz, khz, sf, cr = float(mhz), float(khz), int(sf), int(cr)
    if not (137 <= mhz <= 1020 or 2400 <= mhz <= 2500) or not any(abs(khz - b) < 0.05 for b in BANDWIDTHS) or \
            not 5 <= sf <= 12 or not 5 <= cr <= 8:
        raise ValueError("Those radio settings are outside what LoRa takes: %s" % text)
    return Channel(text, protocol, region_code, "%.3f MHz" % mhz, int(round(mhz * 1e6)), int(round(khz * 1000)), sf,
                   cr, sync_word)


def hop_list(region_code, mode="hop", chosen=None):
    """The channels to listen on in turn. lock: the one chosen. hop: every hopped channel of the region (Kismet's list).
    meshtastic / meshcore: only that protocol's. Channels that hear the same frames are kept once."""
    if mode == "lock":
        return [chosen] if chosen is not None else channels(region_code)[:1]
    out, seen = [], set()
    for channel in channels(region_code):
        if not channel.hopped or (mode in ("meshtastic", "meshcore") and channel.protocol != mode):
            continue
        if channel.air in seen:
            continue
        seen.add(channel.air)
        out.append(channel)
    return out


def default_channel(region_code):
    """Where a fresh install listens first: the region's LongFast, the busiest Meshtastic channel by far."""
    try:
        return meshtastic(region_code, "LONG_FAST")
    except (KeyError, ValueError):
        found = channels(region_code)
        return found[0] if found else None


def region_for(country):
    return COUNTRY_REGION.get((country or "").upper(), "")


def dwell(value):
    try:
        return max(MIN_DWELL, min(MAX_DWELL, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_DWELL


# The serial protocol
_RX = re.compile(r"^(\d{1,12}),RXLOG,(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),([0-9a-fA-F]{2,510})$")


def parse_rxlog(line):
    """(radio clock, RSSI dBm, SNR dB, frame bytes) of one RXLOG line, or None."""
    if isinstance(line, bytes):
        try:
            line = line.decode("ascii")
        except UnicodeDecodeError:
            return None
    if not isinstance(line, str) or len(line) > 1100:
        return None
    match = _RX.fullmatch(line.strip("\r\n").rsplit("\r", 1)[-1].strip())
    if not match:
        return None
    clock, rssi, snr, encoded = match.groups()
    if len(encoded) % 2:
        return None
    rssi, snr = float(rssi), float(snr)
    if not (math.isfinite(rssi) and math.isfinite(snr) and -200 <= rssi <= 20 and -40 <= snr <= 30):
        return None
    return int(clock), rssi, snr, bytes.fromhex(encoded)


def reply_of(line):
    """The CLI's answer in a line ("-> <answer>"), past the echo of what was typed, or None."""
    text = line.decode("ascii", errors="replace") if isinstance(line, bytes) else str(line)
    text = text.rstrip("\r\n").rsplit("\r", 1)[-1].strip()
    i = text.find("-> ")
    return text[i + 3:].strip() if i >= 0 else None


class LineReader:
    """Lines out of a serial port, at most 1100 bytes each; an overlong line is thrown away whole."""

    def __init__(self, port):
        self.port, self.buf, self.discard = port, bytearray(), False

    def line(self, deadline, clock=time.monotonic):
        while True:
            newline = self.buf.find(b"\n")
            if newline >= 0:
                line = bytes(self.buf[:newline + 1])
                del self.buf[:newline + 1]
                if self.discard:
                    self.discard = False
                    continue
                return line
            if len(self.buf) > 1100:
                self.buf.clear()
                self.discard = True
            if clock() >= deadline:
                return None
            waiting = getattr(self.port, "in_waiting", 0) or 0
            chunk = self.port.read(max(1, min(waiting, 1024)))
            if chunk:
                self.buf += chunk


def probe(port, wait=3.0, clock=time.monotonic):
    """Ask a serial port for LoRaPipe. (version, True) once LoRaPipe answers, (version, False) for a MeshCore CLI that
    is not LoRaPipe (a repeater or room server: it has no rxlog), else None."""
    reader = LineReader(port)
    port.write(b"\r\n")
    start = clock()
    asked, version = 0, None
    while clock() - start < wait:
        if not asked and clock() - start >= 0.2:
            port.write(b"ver\r\n")
            asked = 1
        elif version is not None and asked == 1:
            port.write(b"rxlog off\r\n")
            asked = 2
        line = reader.line(min(start + wait, clock() + 0.2), clock)
        if line is None:
            continue
        answer = reply_of(line)
        if not answer:
            continue
        if version is None and "(Build:" in answer:
            version = answer[:60]
        elif version is not None and asked == 2:
            if "rxlog off" in answer:
                return version, True
            if answer.lower().startswith(("unknown", "error")):
                return version, False
    return (version, False) if version is not None else None
