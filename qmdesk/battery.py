"""The laptop's battery, read from the kernel's power supply folder.

Linux lists every power source in /sys/class/power_supply: the laptop's own batteries (type Battery, scope System or
no scope), the charger (type Mains or USB) and the batteries of a wireless mouse or headset (scope Device), which are
left out. A cyberdeck or a Raspberry Pi on a power bank has no battery here at all, so read() returns None and the
chip stays hidden.
"""

from pathlib import Path

ROOT = Path("/sys/class/power_supply")


def _text(folder, name):
    try:
        return (folder / name).read_text().strip()
    except (OSError, ValueError):
        return ""


def _number(folder, name):
    try:
        return float(_text(folder, name))
    except ValueError:
        return None


def _batteries(root):
    found = []
    try:
        folders = sorted(root.iterdir())
    except OSError:
        return found
    for folder in folders:
        if _text(folder, "type") != "Battery" or _text(folder, "scope") == "Device":
            continue
        if _text(folder, "present") == "0":
            continue
        found.append(folder)
    return found


def _on_mains(root):
    try:
        folders = list(root.iterdir())
    except OSError:
        return None
    seen = None
    for folder in folders:
        if _text(folder, "type") in ("Mains", "USB", "USB_C", "BrickID", "Wireless"):
            online = _text(folder, "online")
            if online in ("0", "1"):
                seen = seen or online == "1"
    return seen


def read(root=ROOT):
    """The battery now, or None when this machine has none.

    {"percent": 0-100, "state": "charging" | "discharging" | "full" | "plugged", "minutes": time to empty when
    discharging or to full when charging, or None when the battery does not say}
    """
    root = Path(root)
    batteries = _batteries(root)
    if not batteries:
        return None
    now = full = power = 0.0
    percents = []
    statuses = []
    for b in batteries:
        statuses.append(_text(b, "status"))
        e_now, e_full = _number(b, "energy_now"), _number(b, "energy_full")
        rate = _number(b, "power_now")
        if e_now is None or not e_full:
            # Some batteries count charge (µAh) and current (µA) instead of energy and power.
            e_now, e_full = _number(b, "charge_now"), _number(b, "charge_full")
            rate = _number(b, "current_now")
        if e_now is not None and e_full:
            now += e_now
            full += e_full
            power += abs(rate or 0)
        capacity = _number(b, "capacity")
        if capacity is not None:
            percents.append(capacity)
    if full:
        percent = 100.0 * now / full
    elif percents:
        percent = sum(percents) / len(percents)
    else:
        return None
    percent = int(round(max(0.0, min(100.0, percent))))

    if "Charging" in statuses:
        state = "charging"
    elif "Discharging" in statuses:
        state = "discharging"
    elif statuses and all(s == "Full" for s in statuses):
        state = "full"
    else:
        # "Not charging" or "Unknown": a full battery on the charger, or a charge limit at, say, 80%.
        mains = _on_mains(root)
        state = "discharging" if mains is False else ("full" if percent >= 99 else "plugged")

    minutes = None
    if full and power > 0:
        if state == "discharging":
            minutes = int(60 * now / power)
        elif state == "charging":
            minutes = int(60 * max(0.0, full - now) / power)
        if minutes is not None and minutes > 48 * 60:     # a battery just plugged in or out reports nonsense
            minutes = None
    return {"percent": percent, "state": state, "minutes": minutes}


def duration(minutes):
    if minutes is None:
        return ""
    if minutes < 60:
        return "%d min" % minutes
    return "%d h %02d min" % (minutes // 60, minutes % 60)


def describe(battery):
    """The chip's text, its colour and its tool tip."""
    p, state, minutes = battery["percent"], battery["state"], battery["minutes"]
    if state == "charging":
        tip = "Battery %d%%, charging" % p + (", %s to full" % duration(minutes) if minutes else "")
        return "⚡ %d%%" % p, "ok", tip
    if state in ("full", "plugged"):
        return "%d%%" % p, "ok" if state == "full" else "", "Battery %d%%, on the charger" % p
    tip = "Battery %d%%" % p + (", about %s left" % duration(minutes) if minutes else ", on battery")
    if p <= 10:
        return "%d%%" % p, "bad", tip
    if p <= 20:
        return "%d%%" % p, "warn", tip
    return "%d%%" % p, "", tip


# Kal (0.2.52): on battery at this charge or less, a running wardrive is saved and stopped before the battery dies.
STOP_AT = 10
# A wardrive started again below STOP_AT (the charger is far away) is saved and stopped once more here.
LAST_STOP_AT = 3


def stop_level(battery, armed):
    """The level a running wardrive is stopped at from now on, and whether to stop it now.

    `armed` is the level the last call returned (STOP_AT to begin with; None once both stops are used). Charged
    back above STOP_AT, it is STOP_AT again. Only a battery running down stops a drive: on the charger it never does.
    """
    if not battery:
        return armed, False
    percent = battery["percent"]
    if percent > STOP_AT:
        return STOP_AT, False
    if battery["state"] != "discharging" or armed is None or percent > armed:
        return armed, False
    return (LAST_STOP_AT if percent > LAST_STOP_AT else None), True


# Warnings while on battery: once each time the charge falls past one of these.
WARN_AT = (20, 10, 5)


def warning(previous, battery):
    """A warning to show when the charge has just fallen past a threshold, else None."""
    if not battery or battery["state"] != "discharging" or previous is None:
        return None
    for level in sorted(WARN_AT):
        if battery["percent"] <= level < previous:
            left = duration(battery["minutes"])
            return "Battery at %d%%%s. Plug in the charger soon." % (
                battery["percent"], " (about %s left)" % left if left else "")
    return None
