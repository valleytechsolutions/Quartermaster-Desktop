"""The HackberryPi CM5: a Raspberry Pi Compute Module 5 handheld with a 4" 720 x 720 touch screen, a BlackBerry
keyboard with an optical trackpad, and a 5000 mAh battery read by a MAX17048 fuel gauge.

What the app does differently on one:
- Every page is laid out for the small square screen (widgets.is_square), with the counters in one slim row.
- The battery chip reads the MAX17048 straight from its I2C bus (bus 11, address 0x36) when the kernel has no
  driver for it, as on a stock Raspberry Pi OS or Kali image.
- Alt+N and Alt+P step through the pages, since the keyboard has no number row of its own.

The Hackberry installer (hackberry.sh) writes "hackberry" into the device file, so the app knows even before the
screen is up. Without it the device is recognised by the Compute Module 5 and a 720 x 720 screen. QMDESK_DEVICE
overrides both (QMDESK_DEVICE=hackberry, or QMDESK_DEVICE=none to turn it off).
"""

import os
from pathlib import Path

from .prefs import PATH as PREFS_PATH

NAME = "HackberryPi CM5"
DEVICE_FILE = Path(PREFS_PATH).parent / "device"
MODEL = Path("/proc/device-tree/model")
SCREEN = (720, 720)

# The fuel gauge, as wired on the HackberryPi CM5 (the same bus as the touch screen and the Stemma QT port).
GAUGE_BUS, GAUGE_ADDRESS = 11, 0x36
REG_VCELL, REG_SOC, REG_CRATE = 0x02, 0x04, 0x16
I2C_SLAVE = 0x0703


def _text(path):
    try:
        return Path(path).read_text(errors="replace").replace("\x00", "").strip()
    except OSError:
        return ""


def is_cm5(model_path=MODEL):
    return "compute module 5" in _text(model_path).lower()


def detect(screen=None, model_path=MODEL, device_file=None, env=None):
    """True on a HackberryPi CM5. screen is the (width, height) of the display, when known."""
    env = os.environ if env is None else env
    forced = env.get("QMDESK_DEVICE", "").strip().lower()
    if forced:
        return forced == "hackberry"
    if _text(device_file or DEVICE_FILE).lower() == "hackberry":
        return True
    if not is_cm5(model_path):
        return False
    if screen is None:
        return False
    w, h = screen
    return sorted((w, h)) == sorted(SCREEN)


def _word(fd, register):
    """One 16-bit register of the MAX17048, high byte first."""
    os.write(fd, bytes([register]))
    data = os.read(fd, 2)
    if len(data) != 2:
        raise OSError("short read from the fuel gauge")
    return data[0] << 8 | data[1]


def read_gauge(bus=GAUGE_BUS, address=GAUGE_ADDRESS, word=None):
    """The battery from the MAX17048, in battery.read()'s form, or None when it cannot be read (no i2c-dev, no
    permission: the installer puts your user in the i2c group). word(register) stands in for the bus in tests."""
    fd = None
    if word is None:
        try:
            import fcntl
            fd = os.open("/dev/i2c-%d" % bus, os.O_RDWR)
            fcntl.ioctl(fd, I2C_SLAVE, address)
        except (ImportError, OSError):
            if fd is not None:
                os.close(fd)
            return None
        word = lambda register: _word(fd, register)  # noqa: E731
    try:
        soc = word(REG_SOC)
        volts = word(REG_VCELL) * 78.125e-6
        try:
            crate = word(REG_CRATE)
        except OSError:
            crate = None
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)
    return from_registers(soc, volts, crate)


def from_registers(soc, volts, crate=None):
    """The battery from the gauge's raw state of charge (1/256 % steps), cell voltage and charge rate (signed,
    0.208 % an hour per step)."""
    if not 2.5 <= volts <= 4.5:          # nothing on the bus answers like a battery
        return None
    percent = int(round(max(0.0, min(100.0, soc / 256.0))))
    rate = None
    if crate is not None:
        if crate >= 0x8000:
            crate -= 0x10000
        rate = crate * 0.208            # % of the battery an hour; above 0 while charging
    if rate is not None and rate > 0.5:
        state = "full" if percent >= 99 else "charging"
    elif rate is not None and rate < -0.5:
        state = "discharging"
    else:
        # Holding steady: full on the charger, or a gauge that does not tell the rate. Unplugged is the safe guess,
        # so the low battery warnings still come.
        state = "full" if percent >= 99 and volts > 4.1 else "discharging"
    minutes = None
    if rate:
        if state == "discharging":
            minutes = int(60 * percent / -rate)
        elif state == "charging":
            minutes = int(60 * (100 - percent) / rate)
        if minutes is not None and not 0 < minutes <= 48 * 60:
            minutes = None
    return {"percent": percent, "state": state, "minutes": minutes}
