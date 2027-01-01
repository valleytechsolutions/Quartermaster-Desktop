"""The detections the desktop app adds to and corrects in the engine's: ADULT DEVICE (adult toys), Flock cameras heard without
Deep scan, and the false alarms taken out (fleet routers as Axon, a desk sign as a Flipper Zero).

Every rule has the sightings it must catch and, next to them, the look-alikes it must leave alone.
"""

import os
import time

from quartermaster import config, drive_watch, recon, tones
from quartermaster.recon_engine import Recon

from qmdesk import adult, detectfit, enginefit
from qmdesk.core import Controller
from qmdesk.deskwatch import DeskWatch, ReconSound
from qmdesk.settingspage import upgrade

enginefit.apply()

LOVENSE_LUSH = "53300001-0023-4bd4-bbd5-a6920e4c5653"
NORDIC_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RANDOM, PUBLIC = 1, 0


def ble(name=None, uuids=(), manufacturer=None, service_data=None, address="D0:11:22:33:44:55", kind=RANDOM):
    ad = recon.advertisement_from_properties(name, uuids, manufacturer, service_data) or b"\x02\x01\x06"
    return recon.classify_ble(address, kind, ad)


def graded(result):
    return result.get("category"), result.get("confidence")


# 18+: the matcher

def test_lovense_by_its_service_even_when_renamed():
    maker, confidence, evidence = adult.match("My headphones", [LOVENSE_LUSH])
    assert maker == "Lovense or compatible (Lush)" and confidence == recon.STRONG and "service" in evidence
    assert adult.match("", [LOVENSE_LUSH.upper()])[1] == recon.STRONG
    # A model nobody has listed yet is still one of the family.
    assert adult.match("", ["7a7a0001-0029-4bd4-bbd5-a6920e4c5653"])[0] == "Lovense or compatible"


def test_a_long_model_name_is_shown_whole():
    # Cut at the 31 characters the Cardputer's screen holds, a Mission 2 read as a Mission.
    for letters, model in (("CA", "Mission 2"), ("AN", "Lush Anal"), ("BA", "Solace Pro"), ("F", "Sex Machine"),
                           ("FS", "Mini Sex Machine")):
        by_name = ble("LVS-%s001" % letters)
        assert by_name["vendor"] == "Lovense or compatible (%s)" % model, by_name["vendor"]
        service = "%s0001-0023-4bd4-bbd5-a6920e4c5653" % (letters + "0")[:2].encode().hex()      # F is "F0"
        assert ble(None, [service])["vendor"] == "Lovense or compatible (%s)" % model, service
    assert ble("LVS-SexMachine01")["vendor"] == "Lovense or compatible (SexMachine)"


def test_lovense_by_its_name():
    assert adult.match("LVS-Lush36")[:2] == ("Lovense or compatible (Lush)", recon.MEDIUM)
    assert adult.match("LVS-Z001")[0] == "Lovense or compatible (Hush)"
    assert adult.match("LVS-Gemini01")[0] == "Lovense or compatible (Gemini)"
    assert adult.match("LVS-??")[0] == "Lovense or compatible"


def test_other_makers_by_their_own_names():
    for name, maker in (("The Handy", "The Handy"), ("OHD_hw1_4f2a", "The Handy"), ("HISMITH", "Hismith or compatible"),
                        ("\x07HISMITH", "Hismith or compatible"), ("OhMiBod LUMEN", "OhMiBod"),
                        ("KEON WIFI", "Kiiroo"), ("Tiani Harmony", "LELO"), ("PROSTATE VIBE", "Lovehoney"),
                        ("MV Tenuto   ", "MysteryVibe"), ("MV Tenuto", "MysteryVibe"), ("Vibratissimo", "Vibratissimo"),
                        ("ZALO-Queen", "ZALO"), ("Smart Mini Vibe 2", "Magic Motion"), ("XXD-Lush3", "XiuXiuDa")):
        found = adult.match(name)
        assert found is not None and found[0] == maker and found[1] == recon.MEDIUM, name
    assert adult.match("", (), {adult.SVAKOM_COMPANY: adult.SVAKOM_DATA}) == (
        "Svakom", recon.STRONG, "Svakom's own mark in the advertisement")


def test_look_alikes_are_not_18_plus():
    for name in ("lvs-lush36", "LVS-", "LVS", "LOVE-Egg", "Sync", "Nova", "Wand", "Pearl", "Launch", "Titan",
                 "the handy", "The Handy 2", "HISMITH2", "Hismith", "OhMiBod", "LUNA 3", "UFO", "BEAR", "BT05",
                 "MV", "Keon", "KEON2", "Lovense", "Vibe", "ZALO", "Utim", "OHD_hw9_1", "Eropair",
                 "Penguin-2023456789"):
        assert adult.match(name) is None, name
    # The stock serial service of countless gadgets, a look-alike family of other makers, and another
    # company's number without Svakom's own bytes.
    assert adult.match("", [NORDIC_UART]) is None
    assert adult.match("", ["53300031-0060-4bd4-bbe5-a6920e4c5663"]) is None
    assert adult.match("", ["4bd4-bbd5-a6920e4c5653", None, 7]) is None
    assert adult.match("", (), {adult.SVAKOM_COMPANY: b"SVA"}) is None
    assert adult.match("", (), {0x005D: b"\x00\x00\x27\x15", 0x026C: b"\xff\x21"}) is None


# ADULT DEVICE: what Dragon Detector's adult mode and Mayhem's toy remote add

SERIAL_FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"


def test_we_vibe_and_satisfyer_by_their_own_services():
    assert adult.match("", [adult.WEVIBE_SERVICE])[:2] == ("We-Vibe", recon.MEDIUM)
    assert adult.match("Bedroom", [adult.SATISFYER_SERVICE.upper()])[:2] == ("Satisfyer", recon.MEDIUM)
    assert graded(ble(None, [adult.WEVIBE_SERVICE])) == ("adult", recon.MEDIUM)
    assert graded(ble(None, [adult.SATISFYER_SERVICE])) == ("adult", recon.MEDIUM)
    # TI's other services on the same base (a SensorTag's, an OAD update) and a near miss are nothing.
    for other in ("f000aa00-0451-4000-b000-000000000000", "f000ffc0-0451-4000-b000-000000000000",
                  "f000bb04-0451-4000-b000-000000000000", "51361500-c5e7-47c7-8a6e-47ebc99d80e9"):
        assert adult.match("", [other]) is None, other
        assert ble(None, [other])["category"] is None, other


def test_love_names_need_a_serial_service_beside_them():
    assert adult.match("LOVE-Egg", [SERIAL_FFF0])[:2] == ("Lovense or compatible", recon.MEDIUM)
    assert adult.match("LOVE-A1", [NORDIC_UART])[1] == recon.MEDIUM
    assert adult.match("LOVE-A1", (), None, {0xfff0})[1] == recon.MEDIUM
    assert graded(ble("LOVE-Egg", ["fff0"])) == ("adult", recon.MEDIUM)
    for name in ("LOVE-Egg", "LOVE-", "LOVE-my car", "LOVE-ünï", "love-egg", "LOVELY"):
        assert adult.match(name) is None, name
    for name in ("LOVE-", "LOVE-my car", "love-egg"):
        assert adult.match(name, [SERIAL_FFF0]) is None, name
    assert ble("LOVE-Egg")["category"] is None and ble("Speaker", ["fff0"])["category"] is None


def test_a_broadcast_toy_remote_in_use():
    """The cheap toys driven by broadcast commands: the phone (or remote) sending one is heard, the toy itself is
    not needed. A mode code is any three bytes after the fixed eight."""
    command = adult.REMOTE_MARK + bytes.fromhex("E49C6C") + bytes.fromhex("038FAE")
    maker, confidence, evidence = adult.match("", (), {adult.REMOTE_COMPANY: command})
    assert maker == adult.REMOTE and confidence == recon.STRONG and "being driven" in evidence
    assert graded(ble(None, (), {adult.REMOTE_COMPANY: command})) == ("adult", recon.STRONG)
    stop = adult.REMOTE_MARK + bytes.fromhex("E5157D")
    assert graded(ble(None, (), {adult.REMOTE_COMPANY: stop})) == ("adult", recon.STRONG)
    for data in (adult.REMOTE_MARK, adult.REMOTE_MARK[:7] + b"\x00" + b"\x01\x02\x03",
                 b"\x00" + adult.REMOTE_MARK + b"\x01\x02\x03"):
        assert adult.match("", (), {adult.REMOTE_COMPANY: data}) is None, data.hex()
    assert adult.match("", (), {0x0006: command}) is None                    # another company's number
    assert drive_watch.ble_hint(sighting("", (), {adult.REMOTE_COMPANY: command})) == "adult"
    assert drive_watch.ble_hint(sighting("", [adult.WEVIBE_SERVICE])) == "adult"
    assert drive_watch.ble_hint(sighting("LOVE-Egg", [SERIAL_FFF0])) == "adult"
    assert drive_watch.ble_hint(sighting("LOVE-Egg")) is None


# ADULT DEVICE: in Recon's classifier, in a wardrive and in Settings

def test_18_plus_is_a_kind_of_its_own():
    assert recon.CATEGORY_LABELS["adult"] == "ADULT DEVICE" and recon.CATEGORY_SHORT["adult"] == "ADULT"
    assert "adult" in recon.CATEGORIES and "adult" in drive_watch.TYPES
    assert drive_watch.LABELS["adult"] == "ADULT DEVICE" and drive_watch.NAMES["adult"] == "Adult devices"
    assert drive_watch.DEFAULT_TONES["adult"] == "oolala" and tones.name("oolala") == "Oo la la"
    assert "adult" not in drive_watch.FIRST_HIT          # one stray advert never alerts
    found = ble("LVS-Lush36")
    assert graded(found) == ("adult", recon.MEDIUM) and found["label"] == "ADULT DEVICE"
    assert found["vendor"] == "Lovense or compatible (Lush)" and found["name"] == "LVS-Lush36"
    renamed = ble("Kitchen speaker", [LOVENSE_LUSH])
    assert graded(renamed) == ("adult", recon.STRONG) and renamed["confidence_name"] == "Strong signature"
    assert graded(ble("MV Poco     ")) == ("adult", recon.MEDIUM)
    assert graded(ble(None, (), {adult.SVAKOM_COMPANY: adult.SVAKOM_DATA})) == ("adult", recon.STRONG)
    for name in ("Sync", "LOVE-Egg", "JBL Flip 5", "lvs-lush36"):
        assert ble(name)["category"] is None, name
    assert ble("Speaker", [NORDIC_UART])["category"] is None
    # What the engine is sure of stays what it is.
    axon = ble("LVS-Lush36", ["fc81"], {0x034D: b"\x01"})
    assert graded(axon) == ("axon", recon.STRONG)


def test_18_plus_survives_the_settings_file_and_an_update(tmp_path):
    path = tmp_path / "config.json"
    cfg = config.load(os.devnull)
    cfg.update(drive_alert_types=list(drive_watch.TYPES), recon_categories=list(recon.CATEGORIES),
               drive_alert_sounds=dict(cfg["drive_alert_sounds"], adult="owl"))
    config.save(cfg, path)
    back = config.load(path)
    assert "adult" in back["drive_alert_types"] and "adult" in back["recon_categories"]
    assert back["drive_alert_sounds"]["adult"] == "owl"
    # ADULT DEVICE is off by default: an install that had the 18+ kind switched on by version 6 has it taken off
    # once, gets the Oo la la in place of the scream, and nothing else changes.
    old = config.load(os.devnull)
    old["direct_scan"] = True                              # as every install has it since version 8
    old.update(drive_alert_types=["flock", "mine", "adult"], recon_categories=["flock", "ring", "adult"],
               drive_alert_sounds={"flock": "crow", "adult": "scream"})
    changes = upgrade(old, 6)
    assert changes == {"drive_alert_types": ["flock", "mine"], "recon_categories": ["flock", "ring"],
                       "drive_alert_sounds": {"flock": "crow", "adult": "oolala"}}
    assert "drive_alert_sounds" not in upgrade(dict(old, drive_alert_sounds={"adult": "owl"}), 6)     # your pick stays
    assert upgrade(old, 7) == {}                           # ticked again after the update: it stays on
    for applied in (0, 1, 2, 5):
        fresh = upgrade(config.load(os.devnull), applied)
        assert "adult" not in fresh["drive_alert_types"] and "adult" not in fresh["recon_categories"], applied
        assert fresh.get("drive_alert_sounds", {}).get("adult", "oolala") == "oolala"
    fresh = upgrade(config.load(os.devnull), 0)
    assert fresh["drive_alert_sounds"]["adult"] == "oolala"
    assert "flock" in fresh["drive_alert_types"] and "axon" in fresh["recon_categories"]


def test_watch_for_everything_leaves_adult_device_to_you():
    """It is opt-in: "Watch for everything" neither switches it on nor turns it off, and does not need it."""
    from qmdesk.settingspage import everything, watching_everything
    cfg = config.load(os.devnull)
    on = everything(dict(cfg, drive_alert_types=[], recon_categories=[]))
    assert "adult" not in on["drive_alert_types"] and "adult" not in on["recon_categories"]
    assert "flock" in on["drive_alert_types"] and "hacker" in on["recon_categories"]
    assert watching_everything(dict(cfg, **on))
    kept = everything(dict(cfg, drive_alert_types=["adult"], recon_categories=["adult"]))
    assert "adult" in kept["drive_alert_types"] and "adult" in kept["recon_categories"]


class Player:
    failed = False

    def __init__(self):
        self.played = []

    def play(self, tone, volume="high", kind=None, priority=50, preview=False):
        self.played.append((tone, kind))
        return True

    def available(self):
        return True


class Fix:
    def snapshot(self):
        return {"valid": True, "latitude": 40.0, "longitude": -83.0}


def drive(tmp_path, types=None):
    now = [5000.0]
    cfg = config.load(os.devnull)
    cfg["drive_alert_types"] = list(types if types is not None else drive_watch.TYPES)
    player = Player()
    watch = DeskWatch(cfg, Fix(), tmp_path, player=player, threads=False, monotonic=lambda: now[0])
    watch.start(time.time())
    now[0] += drive_watch.START_SILENCE + 1
    return watch, player, now


def sighting(name="", uuids=(), manufacturer=None, address="D0:11:22:33:44:55", kind=RANDOM, rssi=-60):
    return {"address": address, "address_type": kind, "name": name, "uuids": list(uuids),
            "manufacturer": dict(manufacturer or {}), "service_data": {}, "rssi": rssi}


def test_a_wardrive_alerts_on_adult_device_with_its_tone(tmp_path):
    watch, player, now = drive(tmp_path)
    watch.offer_ble(sighting("LVS-Lush36"))
    watch.drain()
    assert not watch.alerts                              # heard once: not yet
    now[0] += 2
    watch.offer_ble(sighting("LVS-Lush36"))
    watch.drain()
    assert [a["category"] for a in watch.alerts] == ["adult"]
    shown = watch.alerts[0]
    assert shown["label"] == "ADULT DEVICE" and shown["vendor"] == "Lovense or compatible (Lush)"
    assert player.played == [("oolala", "adult")]
    now[0] += 2
    watch.offer_ble(sighting("LVS-Lush36"))
    watch.drain()
    assert len(watch.alerts) == 1 and len(player.played) == 1          # the same toy is one alert
    watch.stop()


def test_18_plus_turned_off_does_not_alert_and_other_gadgets_are_not_even_graded(tmp_path):
    watch, player, now = drive(tmp_path, types=["flock", "axon"])
    for _ in range(3):
        now[0] += 2
        watch.offer_ble(sighting("LVS-Lush36"))
        watch.drain()
    assert not watch.alerts and not player.played
    assert drive_watch.ble_hint(sighting("LVS-Lush36")) == "adult"
    assert drive_watch.ble_hint(sighting("Kitchen", [LOVENSE_LUSH])) == "adult"
    for plain in (sighting("JBL Flip 5"), sighting("Sync"), sighting("", [NORDIC_UART]),
                  sighting("", (), {0x0006: b"\x01\x09"}), sighting()):
        assert drive_watch.ble_hint(plain) is None
    # The engine's own hints are what they were.
    assert drive_watch.ble_hint(sighting("", (), {0x034D: b"\x01"})) == "axon"
    assert drive_watch.ble_hint(sighting("FS Ext Battery")) == "?"
    watch.stop()


def test_recon_lists_adult_device_and_sounds_its_tone(tmp_path):
    cfg = config.load(os.devnull)
    cfg["recon_categories"] = list(recon.CATEGORIES)
    scan = Recon(cfg, Fix(), root=tmp_path, adapters=[], ble=None)
    scan.observe("ble", sighting("Kitchen", [LOVENSE_LUSH]), now=100.0)
    device = scan.devices[("ble", "D0:11:22:33:44:55")]
    assert device["category"] == "adult" and device["label"] == "ADULT DEVICE"
    assert scan.alerts and scan.alerts[0]["category"] == "adult" and scan.alerts[0]["label"] == "ADULT DEVICE"
    player = Player()
    sound = ReconSound(player, lambda: scan, clock=lambda: 50.0)
    sound.play()
    assert player.played == [("oolala", "adult")]
    # Its tone turned off in Drive Alerts, in any of the three ways: Recon's ordinary beep, not the Oo la la.
    assert sound.tone_for("adult", cfg) == "oolala" and sound.tone_for("adult", None) == "oolala"
    for change in ({"drive_alert_mute": ["adult"]}, {"drive_alert_tones": False},
                   {"drive_alert_sounds": {"adult": "silent"}}):
        assert sound.tone_for("adult", dict(cfg, **change)) == "beep", change
    assert sound.tone_for("flock", dict(cfg, drive_alert_mute=["adult"])) == "crow"
    assert sound.tone_for("adult", dict(cfg, drive_alert_sounds={"adult": "owl"})) == "owl"
    cfg["recon_categories"] = ["flock"]                  # taken off the watch list: not shown
    off = Recon(cfg, Fix(), root=tmp_path, adapters=[], ble=None)
    off.observe("ble", sighting("Kitchen", [LOVENSE_LUSH]), now=100.0)
    assert off.devices[("ble", "D0:11:22:33:44:55")]["category"] is None and not off.alerts


# Flock without Deep scan

def test_a_flock_setup_network_named_after_its_own_address():
    known = recon.classify_wifi("70:C9:4E:7F:68:FF", "Flock-7F68FF")
    # A module maker's block that cameras are heard from: it alerts, and is not called certain.
    assert graded(known) == ("flock", recon.MEDIUM) and known["vendor"] == "Flock Safety"
    assert "named after its own address" in known["evidence"] and "spoofable" in known["evidence"]
    assert "Flock cameras are heard from" in known["evidence"]
    assert graded(recon.classify_wifi("08:3A:88:0A:1B:2C", "FLOCK-0A1B2C")) == ("flock", recon.MEDIUM)
    # The name agrees with the address on a block nobody has listed: two signs, medium.
    other = recon.classify_wifi("B8:27:EB:12:AB:CD", "Flock-12ABCD")
    assert graded(other) == ("flock", recon.MEDIUM) and "heard from" not in other["evidence"]
    # Strong only in the one block that is Flock's own.
    own = recon.classify_wifi("B4:1E:52:01:02:03", "Flock-010203")
    assert graded(own) == ("flock", recon.STRONG) and "Flock Safety's own address block" in own["evidence"]
    # Every such network in the field data is written in capitals: small letters are somebody's imitation.
    assert graded(recon.classify_wifi("08:3A:88:0A:1B:2C", "FLOCK-0a1b2c")) == ("flock", recon.LOW)
    assert graded(recon.classify_wifi("B4:1E:52:0A:1B:2C", "Flock-0a1b2c")) == ("flock", recon.MEDIUM)   # its block


def test_flock_names_that_do_not_fit_stay_weak():
    for bssid, ssid in (("70:C9:4E:7F:68:FF", "Flock-123456"),       # not its own address
                        ("08:3A:88:0A:1B:2C", "FLOCK-123DEF"),       # the placeholder name
                        ("72:C9:4E:7F:68:FF", "Flock-7F68FF"),       # a made-up (locally administered) address
                        ("70:C9:4E:7F:68:FF", "Flock"),              # the bare name, which a lure also sends
                        ("AA:BB:CC:7F:68:FF", "Flock-7F68FF")):      # locally administered again
        found = recon.classify_wifi(bssid, ssid)
        assert graded(found) == ("flock", recon.LOW), (bssid, ssid)
    imitation = recon.classify_wifi("00:11:22:33:44:55", "Flock-123456")
    assert "imitation" in imitation["evidence"]
    for ssid in ("The Flock House", "Flockers", "Flock-7F68F", "Flock-7F68FFA", "flock-7f68ff ", "Flock_7F68FF",
                 "MyFlock-7F68FF"):
        found = recon.classify_wifi("00:11:22:7F:68:FF", ssid)
        assert found.get("confidence", 0) < recon.MEDIUM, ssid
    assert recon.classify_wifi("00:11:22:33:44:55", "Flockers")["category"] is None
    # Flock's own registered block is medium by itself, as before.
    assert graded(recon.classify_wifi("B4:1E:52:01:02:03", "")) == ("flock", recon.MEDIUM)
    assert drive_watch.wifi_hint("B8:27:EB:12:AB:CD", "Flock-12ABCD") == "?"


def test_the_old_flock_battery_by_name_and_address_block():
    for prefix in ("EC:1B:BD", "58:8E:81", "90:35:EA", "CC:CC:CC", "B4:E3:F9", "04:0D:84", "F0:82:C0", "1C:34:F1",
                   "94:34:69", "38:5B:44"):
        found = ble("FS Ext Battery", address=prefix + ":01:02:03", kind=PUBLIC)
        assert graded(found) == ("flock", recon.MEDIUM), prefix
    assert found["vendor"] == "Flock accessory" and "spoofable" in found["evidence"]
    # The name alone, or the block alone, is what it was: weak, or nothing.
    assert graded(ble("FS Ext Battery", address="EC:1B:BD:01:02:03", kind=RANDOM)) == ("flock", recon.LOW)
    assert graded(ble("FS Ext Battery", address="00:11:22:01:02:03", kind=PUBLIC)) == ("flock", recon.LOW)
    assert ble("Thermostat", address="CC:CC:CC:01:02:03", kind=PUBLIC)["category"] is None
    assert ble("fs ext battery2", address="EC:1B:BD:01:02:03", kind=PUBLIC).get("confidence", 0) < recon.MEDIUM
    assert drive_watch.wifi_hint("CC:CC:CC:01:02:03", "") is None        # a chip maker's block never hints


def test_the_new_flock_battery_by_its_serial_or_its_name():
    serial = ble(None, (), {0x09C8: b"\x01\x02TN72023022000771\x00"})
    assert graded(serial) == ("flock", recon.MEDIUM) and serial["vendor"] == "Xuntong"
    assert "TN72023022000771" in serial["evidence"]
    assert detectfit.battery_serial(b"xxTN#7202-3022 000771") == "TN72023022000771"
    assert detectfit.battery_serial(b"TN1234567") == "" and detectfit.battery_serial(b"TNT TN12345678") == "TN12345678"
    assert detectfit.battery_serial(b"") == "" and detectfit.battery_serial(b"72023022000771") == ""
    # The company number alone is a module maker's: weak, as before.
    assert graded(ble(None, (), {0x09C8: b"\x01\x02\x03\x04"})) == ("flock", recon.LOW)
    assert graded(ble(None, (), {0x09C8: b"TN12"})) == ("flock", recon.LOW)
    assert graded(ble("Penguin-2023456789")) == ("flock", recon.MEDIUM)
    assert graded(ble("Penguin-3112345678")) == ("flock", recon.MEDIUM)
    for name in ("Penguin-9912345678", "Penguin-20234567890", "Penguin-202345678", "penguin-2023456789",
                 "Penguin-20234567ab", "My Penguin-2023456789"):
        assert ble(name).get("confidence", 0) < recon.MEDIUM, name
    # Company and battery name together were medium already.
    assert graded(ble("Penguin-9912345678", (), {0x09C8: b"\x00"})) == ("flock", recon.MEDIUM)


def test_flock_ways_say_what_each_one_hears(tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.hw.refresh()
    ctl.cfg["deep_scan"] = False
    ways = {way: words for way, _, words in ctl.flock_ways()}
    assert "Flock-XXXXXX" in ways["Wi-Fi"] and "batteries" in ways["Bluetooth"]
    assert "ordinary scan cannot hear" in ways["Deep scan"] and "Dragon Detector" not in ways

    class Nodes:
        dragons = {"/dev/ttyACM0": object()}

    ctl.nodes = Nodes()
    listed = ctl.flock_ways()
    assert listed[-1][0] == "Dragon Detector" and listed[-1][1] is True


# False alarms taken out

def test_fleet_routers_are_not_axon():
    assert detectfit.FLEET_BLOCKS and len(detectfit.FLEET_BLOCKS) == 8
    for prefix in ("00:30:44", "00:E0:1C", "00:A0:D5", "28:A3:31", "50:13:9D", "64:CE:6E", "84:DB:2F", "CC:93:4A"):
        address = prefix + ":11:22:33"
        assert recon.classify_wifi(address, "")["category"] is None, prefix
        assert recon.classify_wifi(address, "CityBus WiFi")["category"] is None
        assert ble("IBR900", address=address, kind=PUBLIC)["category"] is None
        assert drive_watch.wifi_hint(address, "") is None
    # A frame from Deep scan is cleared the same way.
    beacon = bytes.fromhex("80000000ffffffffffff") + bytes.fromhex("003044112233") * 2 + bytes(2) + bytes(12) + \
        b"\x00\x03Bus"
    assert recon.classify_wifi("00:30:44:11:22:33", frame=beacon)["category"] is None
    # Axon's own block and its Bluetooth marks are what they were.
    assert graded(recon.classify_wifi("00:25:DF:11:22:33", "")) == ("axon", recon.MEDIUM)
    assert graded(ble(None, ["fe6b"], {0x034D: b"\x01"})) == ("axon", recon.STRONG)
    assert drive_watch.wifi_hint("00:25:DF:11:22:33", "") == "axon"


def test_a_flipper_zero_is_its_three_services_and_nothing_else():
    for uuid in ("3081", "3082", "3083"):
        assert graded(ble(None, [uuid])) == ("hacker", recon.LOW), uuid
        named = ble("Flipper Rokan", [uuid])
        assert graded(named) == ("hacker", recon.MEDIUM) and "service + Flipper name" in named["evidence"]
    assert graded(ble("Flipper Rokan")) == ("hacker", recon.LOW)                 # a name alone can be anything
    assert graded(ble("Headset", ["3082"])) == ("hacker", recon.LOW)
    # The BUSY Bar desk sign: service 0x3080, Flipper Devices' company number, its 0C:FA:22 addresses.
    assert ble(None, ["3080"])["category"] is None
    assert ble("BUSY Bar", ["3080"], {0x0E29: b"\x01"})["category"] is None
    assert ble(None, (), {0x0E29: b"\x01\x02"})["category"] is None
    assert ble(None, (), {0x0E29: b"\x01"}, address="0C:FA:22:01:02:03", kind=PUBLIC)["category"] is None
    assert ble("Desk", (), {0x0006: b"\x01"}, address="0C:FA:22:01:02:03", kind=PUBLIC)["category"] is None
    assert ble(None, None, None, {"3080": b"\x01"})["category"] is None
    assert recon.classify_wifi("0C:FA:22:01:02:03", "BUSY Bar")["category"] is None
    assert ble(None, ["3084"])["category"] is None and ble(None, ["308a"])["category"] is None
    # A real Zero next to those marks is still a Zero, and what else an advert says is still heard.
    assert graded(ble("Flipper Rokan", ["3080", "3081"], {0x0E29: b"\x01"})) == ("hacker", recon.MEDIUM)
    tile = ble(None, ["3080", "feed"])
    assert graded(tile) == ("tile", recon.MEDIUM)
    assert graded(recon.classify_wifi("0C:FA:22:01:02:03", "Flipper_AP")) == ("hacker", recon.LOW)
    assert drive_watch.ble_hint(sighting("", ["00003080-0000-1000-8000-00805f9b34fb"])) is None
    assert drive_watch.ble_hint(sighting("", (), {0x0E29: b"\x01"})) is None
    assert drive_watch.ble_hint(sighting("", ["00003082-0000-1000-8000-00805f9b34fb"])) == "hacker"
    assert drive_watch.wifi_hint("0C:FA:22:01:02:03", "") is None
    # A BUSY Bar with "axon" inside its name has two wrong answers to lose. The second correction grades what the
    # first one left, so the marks taken out do not come back.
    for name in ("Jaxon's Bar", "Klaxon"):
        assert ble(name, ["3080"], {0x0E29: b"\x01"})["category"] is None, name
        assert ble(name, (), {0x0006: b"\x01"}, address="0C:FA:22:01:02:03", kind=PUBLIC)["category"] is None, name
        assert ble(name, ["3080"])["category"] is None, name
    assert graded(ble("Jaxon's tag", ["3080", "feed"], {0x0E29: b"\x01"})) == ("tile", recon.MEDIUM)


def test_axon_inside_another_word_is_not_an_axon_name():
    for name in ("Jaxon's AirPods", "Saxon", "Klaxon-01", "MAXON RC", "taxonomy"):
        found = ble(name)
        assert found["category"] is None and found["name"] == name, name
    for name in ("Axon Body 3", "AXON-X81234567", "My Axon", "BodyWorn 0042", "AB3 Office", "ab2"):
        assert graded(ble(name)) == ("axon", recon.LOW), name
    # What else the advert says still counts, and Axon's own marks never needed a name.
    assert graded(ble("Jaxon's tag", ["feed"])) == ("tile", recon.MEDIUM)
    assert graded(ble("Jaxon", (), {0x034D: b"\x01"})) == ("axon", recon.MEDIUM)
    assert drive_watch.ble_hint(sighting("", ["4fafc201-1fb5-459e-8fcc-c5c9c331914b"])) is None   # every ESP32 demo
    assert drive_watch.ble_hint(sighting("Biscuit Pro", ["4fafc201-1fb5-459e-8fcc-c5c9c331914b"])) == "?"
    biscuit = ble("Biscuit Pro", ["4fafc201-1fb5-459e-8fcc-c5c9c331914b"])
    assert graded(biscuit) == ("hacker", recon.MEDIUM)


def test_what_the_engine_was_sure_of_is_untouched():
    """The wrappers hand back the engine's own answer, the same object, for everything they have no rule for."""
    engine = detectfit._ENGINE
    assert recon.classify_ble is detectfit.classify_ble and recon.classify_wifi is detectfit.classify_wifi
    for args in ((None, ["fd5a"]), ("AirTag", (), {0x004C: bytes.fromhex("1219") + bytes(25)}), ("Ring-1234",),
                 (None, ["3100", "3200", "3300", "3400", "3500"]), ("Pixel Buds",), ("HC-05",)):
        ad = recon.advertisement_from_properties(*args) or b"\x02\x01\x06"
        assert recon.classify_ble("D0:11:22:33:44:55", RANDOM, ad) == engine["ble"]("D0:11:22:33:44:55", RANDOM, ad)
    for bssid, ssid in (("B4:1E:52:01:02:03", "x"), ("00:25:DF:01:02:03", ""), ("00:11:22:33:44:55", "Ring-ab12"),
                        ("00:11:22:33:44:55", "Home"), ("00:11:22:33:44:55", "BlackVue-750"), ("zz", "Home")):
        assert recon.classify_wifi(bssid, ssid) == engine["wifi"](bssid, ssid)
    assert recon.classify_ble("D0:11:22:33:44:55", RANDOM, b"\x05\x09ab") == \
        {"category": None, "confidence": recon.NONE, "payload_valid": False}      # malformed stays malformed
    enginefit.apply()                                    # twice is once
    assert detectfit._ENGINE["ble"] is engine["ble"] and recon.classify_ble is detectfit.classify_ble
    assert drive_watch.TYPES.count("adult") == 1


def test_an_advert_no_rule_can_meet_is_not_read_twice(monkeypatch):
    """Most adverts have no name and nothing the engine knows: those are handed back without a second reading.
    Whatever a rule could still meet without a name (a service, a maker's mark, a serial) is read."""
    read = []
    fields = detectfit.fields
    monkeypatch.setattr(detectfit, "fields", lambda *args: read.append(1) or fields(*args))
    plain = ((None, (), {0x0075: bytes.fromhex("4204018066") + bytes(19)}),          # a phone
             (None, (), {0x004C: bytes.fromhex("1005031c5e4f2a")}),                 # Apple, nearby
             (None, ["180f", "180a"]), (None, [NORDIC_UART]), (None, (), {0x09C7: b"TN72023022000771"}))
    for args in plain:
        ad = recon.advertisement_from_properties(*args) or b"\x02\x01\x06"
        assert recon.classify_ble("D0:11:22:33:44:55", RANDOM, ad) == \
            detectfit._ENGINE["ble"]("D0:11:22:33:44:55", RANDOM, ad)
    assert not read
    marked = (((None, [LOVENSE_LUSH]), "adult", recon.STRONG),
              ((None, (), {adult.SVAKOM_COMPANY: adult.SVAKOM_DATA}), "adult", recon.STRONG),
              ((None, (), {detectfit.XUNTONG: b"TN72023022000771"}), "flock", recon.MEDIUM))
    for args, category, confidence in marked:
        ad = recon.advertisement_from_properties(*args)
        for shape in (ad, bytearray(ad)):
            assert graded(recon.classify_ble("D0:11:22:33:44:55", RANDOM, shape)) == (category, confidence), args
    assert len(read) == 6
    # A name is always read: "Sync" is nobody's, "LVS-Sync" is.
    assert graded(ble("Sync")) == (None, recon.NONE) and graded(ble("LVS-Lush36")) == ("adult", recon.MEDIUM)
    # The old battery is known by its name and the block its address is from, with or without the address read.
    battery = recon.advertisement_from_properties(detectfit.BATTERY_NAME)
    assert graded(recon.classify_ble("58:8E:81:11:22:33", PUBLIC, battery)) == ("flock", recon.MEDIUM)
    assert graded(recon.classify_ble(bytes.fromhex("588e81112233"), PUBLIC, battery)) == ("flock", recon.MEDIUM)
    assert graded(recon.classify_ble("58:8E:81:11:22:33", RANDOM, battery)) == ("flock", recon.LOW)    # the name alone
    assert graded(recon.classify_ble("zz", PUBLIC, battery)) == ("flock", recon.LOW)
