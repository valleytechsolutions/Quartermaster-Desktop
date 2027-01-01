"""The Wi-Fi country: which channels the kernel lets the adapters use.

Many Linux installs leave it at "00", the world rules, which turn 6 GHz off and keep several 5 GHz channels quiet, so
a tri-band adapter hears 2.4 and 5 GHz only. When Settings has no country yet, the computer's time zone names it
(America/New_York is US), and the radio helper tells the kernel, but only while no country is set. A country the system
has stays, unless you picked another one in Settings yourself."""

import os
from pathlib import Path

ZONE_TABLES = ("/usr/share/zoneinfo/zone1970.tab", "/usr/share/zoneinfo/zone.tab")


def time_zone(localtime="/etc/localtime", timezone_file="/etc/timezone"):
    zone = os.environ.get("TZ", "").lstrip(":")
    if "/" in zone and not zone.startswith("/"):
        return zone
    try:
        target = os.path.realpath(localtime)
        if "/zoneinfo/" in target:
            return target.split("/zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        return Path(timezone_file).read_text().split()[0]
    except (OSError, IndexError):
        return ""


def from_time_zone(zone, tables=ZONE_TABLES):
    """The two-letter country of a time zone, or "" when it is unknown or shared by several countries."""
    if not zone:
        return ""
    for table in tables:
        try:
            lines = Path(table).read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) >= 3 and fields[2] == zone:
                codes = fields[0].split(",")
                return codes[0] if len(codes) == 1 else ""
    return ""


def guess(known):
    """The country for Settings from the time zone, when it is one of `known` (the codes Settings offers)."""
    code = from_time_zone(time_zone())
    return code if code in known else ""


def apply(cfg, connect=None):
    """Asks the radio helper to set the Wi-Fi country when the kernel has none. Returns the helper's answer, or None
    when there is no helper or no country to set."""
    country = cfg.get("country")
    if not cfg.get("country_set") or not isinstance(country, str) or len(country) != 2 or not country.isalpha():
        return None
    from quartermaster import radio_helper
    client, _, _ = (connect or radio_helper.connect)()
    if client is None:
        return None
    try:
        if cfg.get("country_picked"):
            try:
                return client.request("set_country", country=country.upper(), replace=True, timeout=10)
            except radio_helper.HelperError:
                pass                    # a helper from before this: it only fills in a missing country
        return client.request("set_country", country=country.upper(), timeout=10)
    except radio_helper.HelperError as exc:
        return {"error": str(exc)[:80]}
    finally:
        client.close()
