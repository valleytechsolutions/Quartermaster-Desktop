from types import SimpleNamespace

import pytest

from qmdesk import WINDOWS
from quartermaster import config, hardware, winble, winwifi
from quartermaster.wifi import ScanUnavailable


def test_native_wifi_record_and_location_permission():
    entry = winwifi.Bss()
    entry.ssid[:4] = b"Test"
    entry.ssid_length = 4
    entry.mac[:] = bytes.fromhex("02AABBCCDDEE")
    entry.rssi, entry.frequency_khz, entry.flags = -53, 5955000, 17
    rsn = bytes.fromhex("0100 000fac04 0100 000fac04 0200 000fac02 000fac08")
    network = winwifi.record(entry, bytes((48, len(rsn))) + rsn + b"\xdd\xff")
    assert (network["ssid"], network["bssid"], network["rssi"]) == ("Test", "02:AA:BB:CC:DD:EE", -53)
    assert (network["frequency"], network["channel"], network["band"]) == (5955, 1, "6")
    assert network["security"] == "WPA2/3"
    with pytest.raises(ScanUnavailable, match="location access"):
        winwifi.check(5)


def test_native_bluetooth_advertisement():
    advert = SimpleNamespace(local_name="Beacon", service_uuids=[],
                             manufacturer_data=[SimpleNamespace(company_id=76, data=b"\x02\x15")],
                             data_sections=[SimpleNamespace(data_type=0x16, data=b"\x6f\xfd\x01\x02")])
    event = SimpleNamespace(advertisement=advert, bluetooth_address=0xAABBCCDDEEFF, bluetooth_address_type=1,
                            raw_signal_strength_in_dbm=-72, transmit_power_level_in_dbm=None)
    item = winble.record(event)
    assert (item["address"], item["address_type"], item["rssi"]) == ("AA:BB:CC:DD:EE:FF", 1, -72)
    assert item["manufacturer"] == {76: b"\x02\x15"}
    assert item["service_data"] == {"0000fd6f-0000-1000-8000-00805f9b34fb": b"\x01\x02"}


@pytest.mark.skipif(not WINDOWS, reason="Windows COM ports")
def test_windows_gps_source_round_trip(tmp_path):
    settings = tmp_path / "config.json"
    cfg = config.load(settings)
    cfg["gps_source"] = "com16"
    config.save(cfg, settings)
    assert config.load(settings)["gps_source"] == "COM16"
    assert hardware.serial_key("com16") == hardware.serial_key("COM16") == "COM16"
