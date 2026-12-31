"""The few places where the desktop app tells the engine it is not a CardputerZero or a Pi.

Kept in one file so an engine sync (tools/sync-engine.sh) never has to be edited by hand."""

from pathlib import Path
import platform

from quartermaster import adsb, wigle
from quartermaster.names import one_line

from . import WINDOWS, __version__

DMI = Path("/sys/class/dmi/id")
DEVICE_TREE_MODEL = Path("/proc/device-tree/model")
PROFILE = "desktop"
RECON_BLE_SECONDS = 0.5


def machine():
    """What the computer is: "LENOVO 82XX" on a laptop, the board name on an ARM cyberdeck."""
    if WINDOWS:
        return "Windows %s" % (platform.machine() or "PC")
    try:
        vendor = one_line((DMI / "sys_vendor").read_text(errors="replace")).strip()
        product = one_line((DMI / "product_name").read_text(errors="replace")).strip()
        found = " ".join(part for part in (vendor, product) if part and part.lower() not in ("default string",
                                                                                              "to be filled by o.e.m."))
        if found:
            return found
    except OSError:
        pass
    try:
        return one_line(DEVICE_TREE_MODEL.read_text(errors="replace")).strip() or "Linux computer"
    except OSError:
        return "Linux computer"


def pre_header(os_version="", *, display_profile="cardputer", _original=wigle.pre_header):
    """The first line of a WiGLE log names the app and the computer it ran on."""
    if display_profile != PROFILE:
        return _original(os_version, display_profile=display_profile)
    model = machine()
    return ["WigleWifi-1.6", "appRelease=Quartermaster Desktop %s" % __version__, "model=%s" % model,
            "release=%s" % (os_version or "unknown"), "device=Quartermaster Desktop", "display=desktop",
            "board=%s" % model, "brand=Valleytech Solutions", "star=Sol", "body=3", "subBody=0"]


def rtl_command(binary, prefix=(), _original=adsb.rtl_command):
    """The engine's rtl_adsb command line, with what the Stick tab sets added: the gain, the correction of the
    stick's frequency error, and the bias tee when it is on and this rtl_adsb has the option (sdrset.py). A
    wardrive's receiver and the Aircraft tab's own both start rtl_adsb through here."""
    from . import adsbfit, sdrset
    if adsbfit.is_dump1090(binary):
        return adsbfit.dump1090_command(binary, prefix)      # dump1090 when installed: adsbfit.py
    args = _original(binary, prefix) + sdrset.adsb_args(binary)
    if WINDOWS and str(binary).lower().endswith(".exe"):
        from . import winrtl
        return winrtl.aircraft_command(args, "-d")
    return args


def apply():
    from . import adsbfit, deskwatch, detectfit, skyfit
    deskwatch.register()
    detectfit.apply()       # after the tones are registered: ADULT DEVICE takes one of them
    skyfit.apply()
    adsbfit.apply()
    from quartermaster import radio_helper
    radio_helper.PI_WORDS.update(missing="Radio helper not found. Run the Desktop installer again.",
                                 no_group="Reboot the computer once so the new radio permission applies.")
    if adsb.rtl_command is not rtl_command:
        adsb.rtl_command = rtl_command
    # Recon reads Bluetooth as often as a wardrive does on the desktop (Maximum coverage: every half second), not
    # once a second as on the CardputerZero: an alert comes sooner, and fewer signal readings are lost to Foxhunt.
    from quartermaster import recon_engine
    recon_engine.BLE_INTERVAL = min(recon_engine.BLE_INTERVAL, RECON_BLE_SECONDS)
    wigle.DISPLAY_SIZES.setdefault(PROFILE, "desktop")
    if wigle.pre_header is not pre_header:
        wigle.pre_header = pre_header
