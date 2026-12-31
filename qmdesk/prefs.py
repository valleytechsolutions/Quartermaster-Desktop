"""Settings of the desktop app alone, kept apart from Quartermaster's own settings file, which keeps only its own."""

import json
import os
from pathlib import Path

from .paths import CONFIG

PATH = CONFIG / "desktop.json"
DEFAULTS = {"plan": "", "show_plan": False, "map_source": "auto",
            "map_engine": "builtin",     # "builtin" (drawn by the app) or "maplibre" (optional, maplibre.py)
            "map_files": [], "keep_awake": True,
            # Look and feel
            "handheld": "auto",         # Automatic, On or Off, applied before the window opens
            "theme": "default",         # one of theme.ORDER: default, light, dark, wdgwars, tactical, arctic, night
            "sidebar": "auto",          # "auto" (compact under 1100 px), "wide", "narrow" (compact, names kept) or "icons"
            "units": "auto",            # "auto" (from the Wi-Fi country), "metric" or "imperial"
            "drive_summary": True,      # the summary of a drive when it stops
            "live_hidden": [],          # live list columns turned off by the user
            "wardrive_split": [],       # map and live list heights
            "map_focus": False,         # the Wardrive map over the whole page
            "lora": True,               # listen with a LoRa radio when one is plugged in
            "lora_hosts": [],           # other meshtasticd to listen to, "host:port"
            # LoRaPipe capture (the LoRa page's Capture tab): region ("" until picked; the first guess is from the
            # country), "hop", "lock", "meshtastic" or "meshcore", the channel to stay on, seconds on each channel
            "lorapipe_region": "", "lorapipe_mode": "hop", "lorapipe_channel": "", "lorapipe_dwell": 30,
            "lora_keys": [],            # channel keys to decode with: {"protocol", "name", "key" or "hashtag"}
            "low_battery_stop": True,   # save and stop a wardrive at 10% battery or less (battery.STOP_AT)
            "rotation": "system",       # "system", "auto" or 0, 90, 180, 270 (display.py)
            "recon_radar": "all",       # what the Recon radar shows: "all", "flagged", "wifi" or "ble"
            "alerts_scope": "every",    # Analyze's Alerts tab: "every" drive, or the "drive" open in Analyze
            # Kismet-style extras: your own networks (spoof alerts), sub-GHz sensors and your car's tyre sensors.
            "my_networks": [], "sensors": "auto", "sensor_plan": "auto", "my_sensors": [],
            "touch_drag": "touch",      # what scrolls a list by dragging: "touch" (a finger) or "mouse" (a finger or
                                        # the mouse, for touch screens that reach Linux as a mouse)
            "sky_filter": "all",        # the Aircraft tab: "all", "military", "civil" or a kind (skypage.TYPE_GROUPS)
            "sky_sort": "near", "sky_view": "map", "sky_rings": True,   # its list's order; "map", "radar" or "3d"; and rings
            # The Aircraft tab (stickpage.AIR_OPTIONS): save its planes for uploads, look up routes and photos, get
            # the aircraft list by itself (and when that was last tried), draw the stick's reach.
            "sky_log": True, "sky_online": True, "sky_types_auto": True, "sky_types_tried": 0, "sky_reach": True,
            "sky_by_altitude": False,
            "sky_decoder": "auto",      # "auto": dump1090 when installed, else rtl_adsb; or "rtl_adsb" (adsbfit.py)
            "adsb_source": "auto", "adsb_hackrf_serial": "", "adsb_adsbee_serial": "",
            # Listen (rtl_fm): what was tuned last
            "listen_preset": "air_guard", "listen_freq": "", "listen_mode": "am", "listen_squelch": 0,
            "listen_gain": "auto", "listen_volume": 70,
            "listen_receiver": "auto",  # "auto": an RTL-SDR stick; or "hackrf:" and a serial (hackrf_listen.py)
            "wars_layer": False,
            # Plan (plans.py): how a drive over every street ends, how wide a sweep between two pins is, the
            # directions spoken aloud, and the plan being driven, so its directions come back after a restart.
            "plan_finish": "start",     # "start" (back where it began), "end" (the end pin) or "anywhere"
            "plan_sweep": 400,          # metres either side of the line between the pins, with no squares picked
            "plan_coverage": "complete", "plan_route": "direct",
            "voice": True, "guiding": "",
            "wars_ground_alerts": True,
            # ADS-B and the RTL-SDR tools (sdrpage.py): the tab last open, the settings every tool shares, and
            # what Spectrum looked at last.
            "sdr_tab": "Aircraft",
            "sdr_ppm": 0,               # the stick's frequency error, parts per million
            "adsb_gain": "max",         # for aircraft: "auto", "max" or a number of dB. rtl_adsb hears far more
                                        # planes at the most gain than with the tuner's own, which it starts on
            "sdr_defaults": 0,          # the RTL-SDR defaults an install has taken (Controller._sdr_defaults)
            "sdr_bias_tee": False,      # 4.5 V on the antenna lead, for an amplifier that needs it
            "sdr_gains": [],            # the gains the stick offers, read by the Stick tab's check
            "spectrum_band": "fm", "spectrum_start": "", "spectrum_end": "", "spectrum_gain": "auto",
            # The Waterfall tab, as it was left (receiverpage.py).
            "rx_hz": 101_100_000, "rx_mode": "wbfm", "rx_width": 180_000, "rx_rate": 0, "rx_gain": "auto",
            "rx_squelch": None, "rx_volume": 70, "rx_source": "stick", "rx_address": "", "rx_size": 8192,
            "rx_palette": "theme", "rx_speed": 25, "rx_auto_levels": True, "rx_low": -100, "rx_high": -30,
            "rx_peaks": True, "rx_bands": True, "rx_marks": True, "rx_smooth": 50, "rx_stereo": True,
            "rx_quiet": False, "rx_centered": False, "rx_auto_mode": True, "rx_steps": {}, "rx_panel": True,
            "rx_trigger": 12, "rx_linger": 3, "rx_longest": 3, "rx_only_open": False, "rx_split": False, "rx_scan": "range",
            "rx_scan_range": "airband",
            # The Recordings tab (recordingspage.py).
            "rec_show": "All", "rec_order": "Newest first", "rec_volume": 70, "rec_skip_quiet": False}


class Prefs(dict):
    def __init__(self, path=PATH):
        super().__init__(DEFAULTS)
        self.path = Path(path) if path else None
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.update({k: v for k, v in data.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
            except (OSError, ValueError):
                pass

    def set(self, key, value):
        self[key] = value
        if self.path is None:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_name("." + self.path.name)
            tmp.write_text(json.dumps(dict(self), indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False
