"""Conservative hints from recorded Bluetooth names, never physical identity."""

import re

VERSION = 1
OPTIONS = (("all", "All types"), ("phone", "Phones"), ("headphones", "Headphones / earbuds"),
           ("airpods", "AirPods"), ("beats", "Beats"), ("tablet", "Tablets"), ("computer", "Computers"),
           ("watch", "Watches"), ("speaker", "Speakers"), ("tracker", "Trackers"),
           ("unknown", "Unknown"), ("conflicting", "Conflicting"))
LABELS = {"phone": "Likely phone", "headphones": "Likely headphones / earbuds", "airpods": "Likely AirPods",
          "beats": "Likely Beats headphones / earbuds", "beats_speaker": "Likely Beats speaker",
          "tablet": "Likely tablet", "computer": "Likely computer", "watch": "Likely watch",
          "speaker": "Likely speaker", "tracker": "Likely tracker", "unknown": "Unknown type",
          "conflicting": "Conflicting type clues", "not_applicable": "Not inferred for Wi-Fi"}
NOTE = "Name-based estimate; recorded names can be changed or imitated."
UNKNOWN = "No supported type clue in recorded Bluetooth names. Manufacturer names and addresses are not enough."
WIFI = "Wi-Fi names do not establish a physical device type."


def _rule(key, pattern, evidence):
    return key, re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])", re.I), evidence


RULES = (
    _rule("airpods", r"air\s*pods?(?:\s*(?:pro|max))?(?:\s*[1-4])?", "AirPods model name"),
    _rule("beats_speaker", r"beats\s+pill(?:\s*\+)?", "Beats Pill speaker model name"),
    _rule("beats", r"powerbeats(?:\s*pro)?|beats\s*(?:fit(?:\s+pro)?|studio(?:\s*\d)?(?:\s*(?:buds|pro|wireless))?|"
          r"solo(?:\s*\d)?|flex|ep|x)", "Beats headphone / earbud model name"),
    _rule("headphones", r"headphones?|headsets?|earbuds?|earphones?|galaxy\s+buds(?:\s*\d)?|pixel\s+buds|"
          r"bose\s+(?:quietcomfort|qc\s*\d*)|(?:wh|wf)[- ]?1000x[a-z0-9]*|jabra\s+elite", "headphone / earbud name"),
    _rule("phone", r"iphone(?:\s*\d{1,2})?(?:\s*(?:pro|max|plus|mini|se))?|(?:smart|mobile|cell)\s*phone|phone|android\s+phone|"
          r"pixel\s*(?:[2-9]|1\d)(?:a|\s+pro|\s+fold)?|pixel\s+fold|"
          r"galaxy\s+(?:s\d{1,2}|a\d{1,2}|note\s*\d+|z\s*(?:fold|flip)\s*\d*)|"
          r"oneplus\s*\d+|redmi\s+(?:note\s*)?\d+|poco\s+[mfx]\d+", "phone model / explicit phone name"),
    _rule("tablet", r"ipad|galaxy\s+tab|pixel\s+tablet|(?:android\s+)?tablet", "tablet model / explicit tablet name"),
    _rule("computer", r"macbook(?:\s*(?:pro|air))?|imac|mac\s+(?:mini|pro|studio)|(?:windows|desktop)\s+pc|laptop|thinkpad|"
          r"dell\s+xps|surface\s+laptop", "computer model / explicit computer name"),
    _rule("watch", r"apple\s+watch|galaxy\s+watch|pixel\s+watch|smart\s*watch|"
          r"garmin\s+(?:venu|forerunner|fenix)|fitbit\s+(?:versa|sense)", "watch model / explicit watch name"),
    _rule("speaker", r"speakers?|homepod|bose\s+soundlink|jbl\s+(?:flip|charge|boombox|go|pulse|xtreme)|"
          r"sonos\s+(?:roam|move)", "speaker model / explicit speaker name"),
    _rule("tracker", r"airtag|(?:galaxy\s+)?smart\s*tag(?:\s*\d)?|tile\s+(?:mate|pro|slim|sticker)|"
          r"chipolo|(?:item\s+|bluetooth\s+)?tracker", "tracker model / explicit tracker name"),
)


def filter_values(value):
    key = str(value or "all").lower()
    if key in ("all", "any"):
        return ()
    if key not in dict(OPTIONS) and key != "not_applicable":
        raise ValueError("Unknown device type filter")
    return {"headphones": ("headphones", "airpods", "beats"), "beats": ("beats", "beats_speaker"),
            "speaker": ("speaker", "beats_speaker")}.get(key, (key,))


class Evidence:
    """One bounded clue per category, while every historical alias is considered."""

    def __init__(self):
        self.clues = {}

    def add(self, name):
        name = str(name or "")[:2048]
        for key, pattern, words in RULES:
            if key not in self.clues and pattern.search(name):
                shown = " ".join(name.split())[:96]
                self.clues[key] = 'Recorded name "%s": %s.' % (shown, words)

    def result(self):
        keys = set(self.clues)
        if keys.intersection(("airpods", "beats")):
            keys.discard("headphones")
        if "beats_speaker" in keys:
            keys.discard("speaker")
        if not keys:
            return "unknown", UNKNOWN
        if len(keys) > 1:
            examples = " ".join(self.clues[key] for key in sorted(keys)[:3])
            return "conflicting", ("Conflicting recorded name clues. " + examples + " " + NOTE)[:700]
        key = keys.pop()
        return key, self.clues[key] + " " + NOTE


def decorate(row, ready=True):
    """Add labels only to bounded result pages, without querying raw observations."""
    row = dict(row)
    if not ready:
        row.update(device_type="unknown", device_type_label="Type hints pending",
                   device_type_evidence="Update the local index to prepare type hints from recorded Bluetooth names.",
                   device_type_confidence="pending")
        return row
    key = row.get("device_type", "unknown")
    row["device_type_label"] = LABELS.get(key, LABELS["unknown"])
    row["device_type_confidence"] = key if key in ("unknown", "conflicting", "not_applicable") else "likely"
    if not row.get("device_type_evidence"):
        row["device_type_evidence"] = WIFI if key == "not_applicable" else UNKNOWN
    return row
