#!/usr/bin/env python3
"""Pictures of every page for the README and the wiki, taken from the demo with no radios and no network.

    QT_QPA_PLATFORM=offscreen python3 tools/screenshots.py [docs/screenshots]

The map is a made-up town drawn by the offline map renderer, so the pictures never depend on a tile server.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

from demo_environment import isolate, load_fonts

# These paths must be replaced before any app module resolves its defaults.
_SANDBOX = tempfile.TemporaryDirectory(prefix="qmdesk-shots-")
isolate(_SANDBOX.name)

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "tests")]

from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import qmdesk  # noqa: E402,F401
assert qmdesk.__version__
from quartermaster import config  # noqa: E402

from mapfixture import make_town  # noqa: E402
from qmdesk import offline, theme, tilemap  # noqa: E402
from qmdesk.boot import BootScreen  # noqa: E402
from qmdesk.core import Controller  # noqa: E402
from qmdesk.window import MainWindow  # noqa: E402

SIZE = (1280, 800)


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "docs" / "screenshots")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(_SANDBOX.name)
    app = QApplication([])
    load_fonts()
    theme.load_fonts()
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)

    boot = BootScreen()
    boot.resize(*SIZE)
    image = QImage(*SIZE, QImage.Format.Format_ARGB32)
    p = QPainter(image)
    boot.render_frame(p, 0.86)
    p.end()
    image.save(str(out / "boot.png"))

    ctl = Controller(cfg=config.load(os.devnull), root=work / "data", demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*SIZE)
    w.show()

    def run(seconds):
        end = time.time() + seconds
        while time.time() < end:
            t = time.time()
            while time.time() - t < 0.5:
                app.processEvents()
                time.sleep(0.02)
            ctl.tick()
            w.refresh()

    def shot(page, name=None):
        w.open_page(page)
        run(1.0)
        w.grab().save(str(out / ("%s.png" % (name or page.lower()))))
        print("saved", name or page.lower())

    run(1.5)
    fix = ctl.gps_fix()
    lat, lon = fix["latitude"], fix["longitude"]
    make_town(work / "town.pmtiles", offline.area_around(lat, lon, 6), maxzoom=14)
    (work / "maps").mkdir()
    os.replace(work / "town.pmtiles", work / "maps" / "Town.pmtiles")
    tilemap.renderer().library = offline.Library(work / "maps")
    tilemap.set_source("offline")

    w.open_page("Recon")
    w.pages["Recon"].toggle()
    run(14)
    shot("Recon")
    items = w.pages["Recon"].radar.items
    flagged = [i for i in items if i.get("flagged")] or items
    if flagged:
        w._hunt_from_radar(flagged[0])
        run(12)
        shot("Foxhunt")
        w.pages["Foxhunt"].geiger.stop()
    if ctl.recon_running:
        w.pages["Recon"].toggle()

    w.open_page("Aircraft")         # listens by itself: the demo has a stick plugged in
    run(6)
    w.pages["Aircraft"]._pick(w.pages["Aircraft"].codes[1])
    shot("Aircraft")
    w.pages["Aircraft"].toggle()
    # Two more tabs of the ADS-B page: the FM band scanned, with a signal marked, and a stick checked and measured.
    page = w.pages["Spectrum"]
    w.open_page("Spectrum")
    page.start()
    run(40)                       # long enough for the waterfall to show what comes and goes
    if page._peaks:
        page.mark(page._peaks[min(1, len(page._peaks) - 1)]["hz"])
    shot("Spectrum")
    page.stop()
    page = w.pages["Stick"]
    w.open_page("Stick")
    page.check()
    run(6)
    page.toggle_measure()
    run(8)
    shot("Stick")
    ctl.stop_stick_job()

    start = ctl.gps.t0
    for i in range(160):          # let the demo mesh be heard along the streets
        ctl.gps.t0 = start - i * 4
        ctl.demo_lora.step()
    ctl.gps.t0 = start
    ctl.hw.take_changes()         # the demo's messages pop up as notes; not in the pictures
    w.open_page("LoRa")
    run(1.0)
    w.pages["LoRa"]._picked(1, 0)
    w.pages["LoRa"].fit_map()
    shot("LoRa")
    lora_page = w.pages["LoRa"]
    lora_page.tabs.setCurrentIndex(2)
    lora_page.messages.choose(next(c["id"] for c in ctl.lora.conversations() if c["label"] == "# LongFast"))
    lora_page.messages.entry.setText("Heading to the water tower, anyone near?")
    lora_page.messages.send()
    ctl.demo_lora.radio._later = [(0, *item[1:]) for item in ctl.demo_lora.radio._later]
    ctl.demo_lora.step()
    lora_page.messages.entry.setText("On my way")
    ctl.hw.take_changes()
    shot("LoRa", "lora-messages")
    lora_page.messages.show_page(0)
    lora_page.messages.back()
    shot("LoRa", "lora-chats")
    lora_page.messages.show_page(1)
    shot("LoRa", "lora-you")
    lora_page.messages.show_page(2)
    shot("LoRa", "lora-channels")
    lora_page.messages.show_page(0)
    lora_page.tabs.setCurrentIndex(3)
    shot("LoRa", "lora-capture")
    lora_page.tabs.setCurrentIndex(1)
    lora_page.packet_show.setCurrentIndex(lora_page.packet_show.findData("nodeinfo"))
    rows = lora_page.packet_rows
    if rows:
        lora_page._packet_picked(next((i for i, p in enumerate(rows) if p.get("raw")), 0), 0)
    shot("LoRa", "lora-packets")
    lora_page.packet_show.setCurrentIndex(0)
    lora_page.tabs.setCurrentIndex(0)

    page = w.pages["Plan"]
    w.open_page("Plan")
    page._tap(lat, lon)
    page._tap(lat, lon + 0.02)
    page.set_mode("start")
    page._tap(lat - 0.002, lon - 0.002)
    page.set_mode("squares")
    end = time.time() + 20
    while (page.pending or page._soon.isActive()) and time.time() < end:
        app.processEvents()
    page.name.setText("Take downtown")
    page._save()
    page._use()
    page.map.fit(page.points)
    page.map.zoom_by(0.3)
    shot("Plan")

    ctl.start_wardrive()
    w.open_page("Wardrive")
    run(75)
    shot("Wardrive")
    shot("Sensors")
    # The same page on an 8" laptop: the side bar folds to icons and nothing is cut off.
    w.resize(960, 600)
    run(1.5)
    shot("Wardrive", "wardrive-small")
    # And turned on its side: every page fits a portrait screen.
    w.resize(600, 960)
    run(1.5)
    shot("Wardrive", "wardrive-portrait")
    shot("Recon", "recon-portrait")
    # And on the HackberryPi CM5's 720 x 720 square screen.
    w.resize(720, 720)
    run(1.5)
    shot("Wardrive", "hackberry-wardrive")
    shot("Recon", "hackberry-recon")
    w.resize(600, 960)
    run(1.0)
    w.rotation.display = PictureDisplay()
    ctl.prefs["rotation"] = "90"
    w.rotation.read()
    w.open_page("Settings")
    page = w.pages["Settings"]
    page.scroll.verticalScrollBar().setValue(page.rot_box.mapTo(page.body, page.rot_box.rect().topLeft()).y() - 90)
    run(0.5)
    w.grab().save(str(out / "settings-display.png"))
    print("saved settings-display")
    page.scroll.verticalScrollBar().setValue(0)
    w.resize(*SIZE)
    run(1.0)
    ctl.stop_wardrive()
    run(2)
    if w.summary is not None:
        w.summary.adjustSize()
        app.processEvents()
        w.summary.grab().save(str(out / "drive-summary.png"))
        print("saved drive-summary")
        w.summary.close()
    w.show_keys()
    app.processEvents()
    w._keys.adjustSize()
    app.processEvents()
    w._keys.grab().save(str(out / "keys.png"))
    w._keys.close()
    print("saved keys")
    page = w.pages["Analyze"]
    w.open_page("Analyze")
    run(2)
    page.load_now()
    shot("Analyze")
    page.tabs.setCurrentIndex(1)
    page.fit_map()
    flagged = [a for a in page.report.alerts if a["lat"] is not None]
    if flagged:
        page._show_alert(flagged[-1], jump=False)
    shot("Analyze", "analyze-map")
    page.tabs.setCurrentIndex(2)
    shot("Analyze", "analyze-security")
    page.tabs.setCurrentIndex(0)
    # Sightings: a few past drives round the same blocks, with the same cameras on most of them.
    from sightfixture import town
    town(ctl.root, lat=lat, lon=lon)
    page = w.pages["Sightings"]
    w.open_page("Sightings")
    page.load_now()
    run(1)
    page.fit()
    shot("Sightings")
    flock = [s for s in page.view if s.category == "flock"]
    if flock:
        page.open_spot(max(flock, key=lambda s: s.drives))
        shot("Sightings", "sightings-detail")
    page.back()
    # Analyze's Alerts tab over the same past drives: a camera picked, and where you were when it was heard.
    page = w.pages["Analyze"]
    w.open_page("Analyze")
    page.show_alerts()
    view = page.alerts_view
    view.load_now()
    view.set_scope("every")
    flock = [s for s in view.view if s.category == "flock"]
    if flock:
        view.open_spot(max(flock, key=lambda s: s.drives))
        if view.rows:
            view.show_detection(view.rows[-1].sid)
    shot("Analyze", "analyze-alerts")
    view.back()
    page.tabs.setCurrentIndex(0)
    # Recon's History tab, over the same past drives and the demo's Recon session.
    recon = w.pages["Recon"]
    w.open_page("Recon")
    recon.show_history()
    recon.history.load_now()
    shot("Recon", "recon-history")
    recon.tabs.setCurrentIndex(0)
    shot("Logs")
    logs = w.pages["Logs"]
    wifi_logs = [f for f in logs._paths if f["kind"] == "Wi-Fi + BT"]
    if wifi_logs:
        logs.open_logs(wifi_logs[:1])
        logs.analyzer.open(logs.analyzer.paths, wait=True)
        logs.analyzer.open_section("wifi")
        w.open_page("Logs")
        run(0.5)
        logs.analyzer.table.selectRow(2)
        logs.analyzer.map.fit_rows()
        shot("Logs", "logs-analyzer")
        logs.show_list()
    for name in ("Hardware", "Nodes", "Settings", "About"):
        shot(name)
    ctl.node_modes.start("biscuit")
    run(4)
    w.pages["Nodes"].show_node_modes()
    shot("Nodes", "node-mode")
    ctl.node_modes.stop(wait=True)
    ctl.stats = demo_stats(work)
    ctl.stats.refresh(wait=True)
    shot("Stats")
    ctl.close()
    print("pictures in", out)


class PictureDisplay:
    """A laptop screen turned to portrait with KDE's tool, for the picture of Settings > Display."""
    can_rotate = True
    tool = type("Tool", (), {"name": "KDE display settings (kscreen-doctor)"})()

    def current(self, hint=None):
        return 90

    def why_not(self):
        return ""


def demo_stats(work):
    """Made-up accounts on the three sites, with a month of growth, so the Stats page has something to show."""
    from quartermaster import accounts
    from qmdesk import stats
    keys = work / "accounts.json"
    accounts.save({"wigle_name": "AIDdemo00000", "wigle_token": "demo-token-000", "wdgwars_key": "0" * 64}, keys)
    numbers = {
        "wigle": {"success": True, "user": "spyglass", "rank": 1520, "monthRank": 88,
                  "statistics": {"discoveredWiFiGPS": 48211, "discoveredBtGPS": 9120, "discoveredCellGPS": 311,
                                 "eventMonthCount": 14, "eventPrevMonthCount": 22, "totalWiFiLocations": 402113,
                                 "first": "2021-04-02"}},
        "wdgwars": {"username": "spyglass", "wifi": 30500, "ble": 7400, "aircraft": 1210, "mesh": 64,
                    "total": 39174, "badges": [1, 2, 3, 4, 5, 6, 7], "gang": "Night Owls",
                    "new_ap_limit": {"used": 812, "limit": 5000}},
        "wardrift": {"characters": [{"name": "Calico", "level": 17, "currency": 2290, "exp_to_next_level": 640,
                                     "faction_id": 3, "class_name": "Ranger"}],
                     "wardrive": {"lifetime": {"access_points_discovered": 41077, "routes_logged": 96,
                                               "threats_flagged": 12}, "streak_days": 5}},
    }
    readers = {"wigle": stats.read_wigle, "wdgwars": stats.read_wdgwars, "wardrift": stats.read_wardrift}
    fetch = {name: (lambda accounts, base, session=None, n=name: stats.Answer(stats.OK, "", readers[n](numbers[n])))
             for name in stats.SERVICES}
    s = stats.Stats(None, accounts_path=keys, fetch=fetch)
    s.data["wardrift_session"] = {"token": "demo", "username": "spyglass"}
    now = time.time()
    for name, end in (("wigle", 48211), ("wdgwars", 39174), ("wardrift", 41077)):
        value = end * 0.72
        points = []
        for day in range(29, 0, -1):
            value += end * 0.28 / 29 * (0.4 + (day * 7919 % 13) / 10)
            points.append([now - day * 86400, int(min(value, end))])
        s.data["history"][name] = points
    return s


if __name__ == "__main__":
    main()
