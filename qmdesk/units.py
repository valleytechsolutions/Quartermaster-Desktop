"""Distances and speeds in the units the driver reads on road signs: miles where the roads use miles, else km."""

MILES_COUNTRIES = {"US", "GB", "LR", "MM", "PR", "GU", "VI", "AS", "MP"}
POINTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def imperial(cfg, prefs):
    """True for miles. Settings > Distance units, else the country set for Wi-Fi."""
    choice = prefs.get("units", "auto") if prefs is not None else "auto"
    if choice in ("metric", "imperial"):
        return choice == "imperial"
    return str((cfg or {}).get("country") or "").upper() in MILES_COUNTRIES


def distance(metres, miles=False):
    if miles:
        mi = metres / 1609.344
        return "%.1f mi" % mi if mi < 100 else "{:,.0f} mi".format(mi)
    km = metres / 1000.0
    return "%.1f km" % km if km < 100 else "{:,.0f} km".format(km)


def speed(mps, miles=False):
    if mps is None:
        return "—"
    return "%d mph" % round(mps * 2.236936) if miles else "%d km/h" % round(mps * 3.6)


def compass(degrees):
    if degrees is None:
        return ""
    return POINTS[int((degrees % 360) / 45.0 + 0.5) % 8]
