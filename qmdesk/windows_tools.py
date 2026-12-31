"""Setup guidance for optional Windows receive tools; no automatic downloads."""

ROOT = r"%LOCALAPPDATA%\Quartermaster Desktop\tools"
SETUP = ("Extract the Windows RTL-SDR tools and their DLLs to " + ROOT + r"\rtl-sdr, "
         "and rtl_433 with its own DLLs to " + ROOT + r"\rtl_433. Restart Quartermaster after installation.")


def missing(name):
    return name + " is missing. " + SETUP


PLAYER = "No sound player found. Install ffplay on PATH or in " + ROOT + r"\ffmpeg\bin, then restart Quartermaster."
