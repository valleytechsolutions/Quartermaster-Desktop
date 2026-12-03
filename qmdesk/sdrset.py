"""The settings every RTL-SDR tool shares: the stick's frequency error, the gain aircraft are heard with, and the
bias tee.

They are kept here, outside the Controller, so that the engine's rtl_adsb command line (enginefit.py) and each
tool's own can read them without knowing the app. The Controller fills them in when it starts and whenever one is
changed on the Stick tab. A tool that is already running keeps what it started with: a change is used the next time
a tool starts. No Qt here.
"""

import math

MAX_GAIN = "49.6"           # the most an R820T tuner gives, in dB
GAIN_LOW, GAIN_HIGH = -9.9, 60.0    # some tuners start below 0 dB; the rtl-sdr programs read -10 as "automatic"
PPM_LOW, PPM_HIGH = -200, 200
# What an R820T or R860 stick offers, in dB: shown until the Stick tab has read the list of the stick plugged in.
USUAL_GAINS = ("0.0", "0.9", "1.4", "2.7", "3.7", "7.7", "8.7", "12.5", "14.4", "15.7", "16.6", "19.7", "20.7",
               "22.9", "25.4", "28.0", "29.7", "32.8", "33.8", "36.4", "37.2", "38.6", "40.2", "42.1", "43.4",
               "43.9", "44.5", "48.0", "49.6")

current = {"ppm": 0, "adsb_gain": "auto", "bias_tee": False, "decoder": "auto"}
DECODERS = ("auto", "rtl_adsb")     # auto: dump1090 when it is installed (adsbfit.py)


def clean_ppm(value):
    """A frequency correction in parts per million, kept inside what a stick can be off by."""
    try:
        return max(PPM_LOW, min(PPM_HIGH, int(round(float(value)))))
    except (TypeError, ValueError, OverflowError):
        return 0


def clean_gain(value):
    """"auto", "max", or a number of dB as text."""
    text = str(value if value is not None else "auto").strip().lower()
    if text in ("", "auto", "automatic"):
        return "auto"
    if text in ("max", "maximum"):
        return "max"
    try:
        number = float(text)
    except ValueError:
        return "auto"
    return "%g" % max(GAIN_LOW, min(GAIN_HIGH, number)) if math.isfinite(number) else "auto"


def load(prefs):
    """Take the three settings from the app's own settings."""
    decoder = prefs.get("sky_decoder", "auto")
    current.update(ppm=clean_ppm(prefs.get("sdr_ppm", 0)), adsb_gain=clean_gain(prefs.get("adsb_gain", "auto")),
                   bias_tee=bool(prefs.get("sdr_bias_tee", False)),
                   decoder=decoder if decoder in DECODERS else "auto")
    return dict(current)


def ppm():
    return current["ppm"]


def gain_value(choice):
    """"auto", or the number of dB a tool is given: "max" is the most the tuner has."""
    choice = clean_gain(choice)
    return MAX_GAIN if choice == "max" else choice


def gain_args(choice, flag="-g"):
    """The tool's gain option: none for "auto" (the tuner sets it), else the number of dB."""
    value = gain_value(choice)
    return [] if value == "auto" else [flag, value]


def ppm_args(flag="-p"):
    return [flag, str(current["ppm"])] if current["ppm"] else []


def bias_args(binary, flag=("-T",)):
    """The bias tee option, only when the setting is on and this very program says in its help that it has it."""
    if not current["bias_tee"]:
        return []
    from . import sdrcheck
    return list(flag) if sdrcheck.has_bias_tee(binary) else []


def adsb_args(binary):
    """What is added to the engine's rtl_adsb command line: the gain, the correction and the bias tee."""
    return gain_args(current["adsb_gain"]) + ppm_args() + bias_args(binary)
