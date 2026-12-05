"""Made-up wardrive logs in every format Import reads, for the tests. Every place is in one made-up place."""

import gzip
import json
from pathlib import Path
import sqlite3
import struct
import time
import zipfile

T0 = 1792942487.0            # 2026-10-25 UTC
LAT, LON = 40.12, -100.34


def biscuit(path, drives=3, per_drive=40, bluetooth=10, cells=3, index=True, settings=True, hidden=False):
    """A Biscuit Manager backup laid out like the real one (format biscuit-backup 1)."""
    path = Path(path)
    con = sqlite3.connect(path)
    con.execute("PRAGMA application_id = %d" % 0x42534442)
    con.execute("PRAGMA user_version = 3")
    con.execute("CREATE TABLE backup_manifest (format TEXT, format_version INTEGER, payload BLOB)")
    con.execute("INSERT INTO backup_manifest VALUES ('biscuit-backup', 1, ?)",
                (json.dumps({"appVersion": "1.0.22 (123)", "driveCount": drives, "platform": "android"}),))
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, generation INTEGER, header BLOB, policy TEXT, "
                "lifecycle TEXT, end_time REAL, visible INTEGER, start_time REAL, mode TEXT, summary BLOB)")
    con.execute("CREATE TABLE observations (row_id INTEGER PRIMARY KEY, session_id TEXT, namespace TEXT, "
                "identity_key TEXT, original_id TEXT, original_identifier TEXT, sequence INTEGER, timestamp REAL, "
                "rssi INTEGER, latitude REAL, longitude REAL, altitude REAL, accuracy REAL, source_node TEXT, "
                "name TEXT, security TEXT, channel INTEGER, radio_source TEXT, detection_method TEXT, "
                "manufacturer TEXT, payload BLOB, captured_frequency_mhz INTEGER)")
    if index:
        con.execute("CREATE INDEX obs_session ON observations(session_id, sequence)")
    con.execute("CREATE TABLE cell_observations (row_id INTEGER PRIMARY KEY, session_id TEXT, identity_key TEXT, "
                "network_key TEXT, timestamp REAL, rssi INTEGER, latitude REAL, longitude REAL, altitude REAL, "
                "accuracy REAL, technology TEXT, operator_name TEXT, mcc TEXT, mnc TEXT, area_code INTEGER, "
                "cell_id INTEGER, physical_cell_id INTEGER, channel INTEGER, is_registered INTEGER)")
    con.execute("CREATE TABLE capture_sources (session_id TEXT, ordinal INTEGER, payload BLOB)")
    con.execute("CREATE TABLE privacy_facts (session_id TEXT, namespace TEXT, identity_key TEXT, cause TEXT, "
                "first_time REAL, decision_sequence INTEGER)")
    con.execute("CREATE TABLE backup_state (name TEXT, payload BLOB)")
    if settings:
        con.execute("INSERT INTO backup_state VALUES ('settings', ?)", (json.dumps(
            {"format": "biscuit-settings", "settings": {"integrations.wigle.apiToken": "SECRET-TOKEN",
                                                       "biscuit.otaWifi.password": "hunter2"}}),))
    ids = []
    for d in range(drives + (1 if hidden else 0)):
        sid = "0000ABCD-0000-0000-0000-%012d" % d
        ids.append(sid)
        start = T0 + d * 86400
        header = {"id": sid, "name": "All Oct %02d, 17:59" % (25 + d), "isImported": False,
                  "preflightExcludedWifiBSSIDs": ["02:00:5E:00:00:%02X" % 1] if d == 0 else [],
                  "preflightExcludedBluetoothMACs": []}
        summary = {"wifiCount": per_drive, "btCount": bluetooth, "name": header["name"]}
        visible = 0 if hidden and d == drives else 1
        con.execute("INSERT INTO sessions VALUES (?, 1, ?, 'legacy-all-occurrences', 'finalized', ?, ?, ?, 'All', ?)",
                    (sid, json.dumps(header), start + 3600, visible, start, json.dumps(summary)))
        con.execute("INSERT INTO capture_sources VALUES (?, 0, ?)",
                    (sid, json.dumps({"deviceName": "TestBiscuit", "source": "BISCUIT"})))
        con.execute("INSERT INTO privacy_facts VALUES (?, 'wifi', ?, 'preflight', ?, 0)",
                    (sid, "02:00:5E:%02X:00:04" % d, start))
        seq = 0
        for i in range(per_drive):
            seq += 1
            mac = "02:00:5E:%02X:%02X:%02X" % (d, i >> 8, i & 255)
            sec = ("[WPA2_PSK]", "[OPEN]", "[WPA_WPA2_PSK]", "[WPA3_SAE]", "[WEP]")[i % 5]
            con.execute("INSERT INTO observations (session_id, namespace, identity_key, original_identifier, "
                        "sequence, timestamp, rssi, latitude, longitude, altitude, accuracy, source_node, name, "
                        "security, channel, captured_frequency_mhz) VALUES (?, 'wifi', ?, ?, ?, ?, ?, ?, ?, 48.5, "
                        "4.6, '02:00:00:00:00:AA', ?, ?, ?, ?)",
                        (sid, mac, mac, seq, start + i * 2.0, -60 - i % 30, LAT + i * 0.0004, LON + d * 0.01,
                         "Net-%d-%d" % (d, i), sec, (1, 6, 11, 44, 149)[i % 5], None if i % 2 else
                         (2412, 2437, 2462, 5220, 5745)[i % 5]))
        con.execute("INSERT INTO observations (session_id, namespace, identity_key, sequence, timestamp, rssi, "
                    "latitude, longitude, name, security, channel) VALUES (?, 'wifi', '02:00:5E:99:99:99', 0, ?, -70, "
                    "0, 0, 'NoFix', '[OPEN]', 6)", (sid, start))
        for i in range(bluetooth):
            seq += 1
            mac = "02:BB:%02X:%02X:%02X:%02X" % (0x41, d, i >> 8, i & 255)
            con.execute("INSERT INTO observations (session_id, namespace, identity_key, sequence, timestamp, rssi, "
                        "latitude, longitude, name, manufacturer) VALUES (?, 'bluetooth', ?, ?, ?, ?, ?, ?, ?, ?)",
                        (sid, mac, seq, start + i * 3.0, -90, LAT, LON + d * 0.01,
                         "Lamp_%02d" % i if i % 2 else "", "004C" if i % 2 else None))
        for i in range(cells):
            con.execute("INSERT INTO cell_observations (session_id, identity_key, network_key, timestamp, rssi, "
                        "latitude, longitude, technology, operator_name, mcc, mnc, area_code, cell_id, channel) "
                        "VALUES (?, ?, ?, ?, -112, ?, ?, 'LTE', 'TestNet', '001', '01', 1234, ?, 850)",
                        (sid, "00101_1234_%d" % (1000000 + i), "00101_1234_%d" % (1000000 + i),
                         start + i * 5.0, LAT, LON, 1000000 + i))
    con.commit()
    con.close()
    return ids


WIGLE_HEADER = ("WigleWifi-1.6,appRelease=2.70,model=Pixel 8,release=14,device=husky,display=x,board=x,"
                "brand=google\nMAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,"
                "CurrentLongitude,AltitudeMeters,AccuracyMeters,RCOIs,MfgrId,Type\n")


def wigle_csv(path, n=20, gz=False, start=0):
    lines = [WIGLE_HEADER]
    for i in range(n):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(T0 + 5000 + i))
        lines.append("aa:bb:cc:00:%02x:%02x,Phone-%d,[WPA2-PSK-CCMP][ESS],%s,6,2437,-55,%.6f,%.6f,30,5,,,WIFI\n"
                     % (start, i, i, stamp, LAT + i * 0.0002, LON))
    lines.append("11:22:33:44:55:66,Tag,Misc [LE],%s,0,,-80,%.6f,%.6f,30,5,,76,BLE\n"
                 % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(T0 + 5000)), LAT, LON))
    data = "".join(lines).encode()
    Path(path).write_bytes(gzip.compress(data) if gz else data)
    return path


def kismet_db(path, packets=True):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE KISMET (kismet_version TEXT, db_version INT, db_module TEXT)")
    con.execute("INSERT INTO KISMET VALUES ('2023-07-R1', 8, 'kismetlog')")
    con.execute("CREATE TABLE devices (first_time INT, last_time INT, devkey TEXT, phyname TEXT, devmac TEXT, "
                "strongest_signal INT, min_lat REAL, min_lon REAL, max_lat REAL, max_lon REAL, avg_lat REAL, "
                "avg_lon REAL, bytes_data INT, type TEXT, device BLOB)")
    con.execute("CREATE TABLE packets (ts_sec INT, ts_usec INT, phyname TEXT, sourcemac TEXT, destmac TEXT, "
                "transmac TEXT, frequency REAL, devkey TEXT, lat REAL, lon REAL, alt REAL, speed REAL, "
                "heading REAL, packet_len INT, signal INT, datasource TEXT, dlt INT, packet BLOB, error INT, "
                "tags TEXT)")
    aps = [("00:11:22:33:44:01", "KisNet", "WPA2-PSK AES-CCMP"), ("00:11:22:33:44:02", "OpenCafe", "None"),
           ("00:11:22:33:44:03", "OldWep", "WEP")]
    t = int(T0) + 20000
    for mac, ssid, crypt in aps:
        dev = {"kismet.device.base.macaddr": mac, "kismet.device.base.type": "Wi-Fi AP",
               "kismet.device.base.channel": "6", "kismet.device.base.frequency": 2437000,
               "kismet.device.base.crypt": crypt,
               "dot11.device": {"dot11.device.last_beaconed_ssid_record": {"dot11.advertisedssid.ssid": ssid}}}
        con.execute("INSERT INTO devices VALUES (?, ?, 'k', 'IEEE802.11', ?, -40, 0, 0, 0, 0, ?, ?, 0, 'Wi-Fi AP', ?)",
                    (t, t + 60, mac, LAT + 0.01, LON + 0.01, json.dumps(dev)))
    con.execute("INSERT INTO devices VALUES (?, ?, 'k', 'IEEE802.11', 'AA:00:00:00:00:09', -40, 0, 0, 0, 0, 40.1, "
                "-100.3, 0, 'Wi-Fi Client', '{}')", (t, t + 60))
    bt = {"kismet.device.base.macaddr": "C0:FF:EE:00:00:01", "kismet.device.base.name": "Watch"}
    con.execute("INSERT INTO devices VALUES (?, ?, 'k', 'Bluetooth', 'C0:FF:EE:00:00:01', -70, 0, 0, 0, 0, 40.1, "
                "-100.3, 0, 'BTLE', ?)", (t, t + 60, json.dumps(bt)))
    if packets:
        for i in range(40):
            mac = aps[i % 2][0]
            con.execute("INSERT INTO packets (ts_sec, phyname, sourcemac, frequency, lat, lon, alt, signal) VALUES "
                        "(?, 'IEEE802.11', ?, 2437000, ?, ?, 50, ?)", (t + i, mac, LAT + i * 0.0003, LON, -50 - i))
    con.commit()
    con.close()
    return path


NETXML = """<?xml version="1.0" encoding="ISO-8859-1"?>
<detection-run kismet-version="2016.07.R1" start-time="Sat Oct 24 10:00:00 2026">
<wireless-network number="1" type="infrastructure" first-time="Sat Oct 24 10:00:00 2026" last-time="Sat Oct 24 10:05:00 2026">
<SSID><type>Beacon</type><encryption>WPA+PSK</encryption><encryption>WPA+AES-CCM</encryption><essid cloaked="false">NetXmlHome</essid></SSID>
<BSSID>00:AA:BB:CC:DD:01</BSSID><channel>11</channel><freqmhz>2462 30</freqmhz>
<snr-info><max_signal_dbm>-48</max_signal_dbm></snr-info>
<gps-info><min-lat>40.12</min-lat><min-lon>-100.34</min-lon><peak-lat>40.1212</peak-lat><peak-lon>-100.3411</peak-lon><avg-lat>40.121</avg-lat><avg-lon>-100.341</avg-lon></gps-info>
<wireless-client number="1" type="fromds"><client-mac>11:11:11:11:11:11</client-mac></wireless-client>
</wireless-network>
<wireless-network number="2" type="probe" first-time="Sat Oct 24 10:00:00 2026"><BSSID>22:22:22:22:22:22</BSSID></wireless-network>
<wireless-network number="3" type="infrastructure" first-time="Sat Oct 24 10:01:00 2026">
<SSID><type>Beacon</type><encryption>None</encryption><essid cloaked="false">FreeNet</essid></SSID>
<BSSID>00:AA:BB:CC:DD:02</BSSID><channel>1</channel>
<gps-info><peak-lat>40.1220</peak-lat><peak-lon>-100.3420</peak-lon></gps-info>
</wireless-network>
</detection-run>
"""

GPSXML = """<?xml version="1.0" encoding="ISO-8859-1"?>
<gps-run gps-version="5" start-time="Sat Oct 24 10:00:00 2026">
<gps-point bssid="GP:SD:TR:AC:KL:OG" time-sec="1792836000" time-usec="0" lat="40.12" lon="-100.34" spd="1" heading="0" fix="3" alt="50"/>
<gps-point bssid="00:AA:BB:CC:DD:01" source="00:AA:BB:CC:DD:01" time-sec="1792836001" time-usec="0" lat="40.1201" lon="-100.3401" spd="1" heading="0" fix="3" alt="50" signal_dbm="-60" noise_dbm="0"/>
<gps-point bssid="00:AA:BB:CC:DD:01" source="00:AA:BB:CC:DD:01" time-sec="1792836009" time-usec="0" lat="40.1205" lon="-100.3405" spd="1" heading="0" fix="3" alt="50" signal_dbm="-50" noise_dbm="0"/>
</gps-run>
"""

NETTXT = """Kismet (http://www.kismetwireless.net)
Sat Oct 24 10:00:00 2026
-----------------

Network 1: BSSID 00:CC:BB:AA:00:01
 Manuf      : Unknown
 First      : Sat Oct 24 10:00:00 2026
 Last       : Sat Oct 24 10:05:00 2026
 Type       : infrastructure
 BSSID      : 00:CC:BB:AA:00:01
   SSID 1
    Type       : Beacon
    SSID       : "TxtNet"
    Encryption : WPA+PSK
    Encryption : WPA+AES-CCM
 Channel    : 6
 Frequency  : 2437 - 120 packets, 100.00%
 Max Seen   : 54000000
 Min Pos    : Lat 40.120000 Lon -100.340000 Alt 50.0 Spd 0.0
 Max Pos    : Lat 40.122000 Lon -100.342000 Alt 50.0 Spd 0.0
 Peak Pos   : Lat 40.121000 Lon -100.341000 Alt 50.0
 Avg Pos    : AvgLat 40.121 AvgLon -100.341 AvgAlt 50.0

Network 2: BSSID 00:CC:BB:AA:00:02
 Type       : probe
 BSSID      : 00:CC:BB:AA:00:02
"""

KISMET_CSV = ("Network;NetType;ESSID;BSSID;Info;Channel;Cloaked;Encryption;Decrypted;MaxRate;MaxSeenRate;Beacon;"
              "LLC;Data;Crypt;Weak;Total;Carrier;Encoding;FirstTime;LastTime;BestQuality;BestSignal;BestNoise;"
              "GPSMinLat;GPSMinLon;GPSMinAlt;GPSMinSpd;GPSMaxLat;GPSMaxLon;GPSMaxAlt;GPSMaxSpd;GPSBestLat;GPSBestLon;"
              "GPSBestAlt;DataSize;IPType;IP;\n"
              "1;infrastructure;LegacyNet;00:DD:EE:FF:00:01;;6;No;WEP;No;54.0;0;10;0;0;0;0;10;IEEE 802.11b+;;"
              "Sat Oct 24 10:00:00 2026;Sat Oct 24 10:05:00 2026;0;-61;0;40.12;-100.34;0;0;40.12;-100.34;0;0;"
              "40.1203;-100.3403;0;0;None;0.0.0.0;\n")

WISCAN = """# $Creator: Network Stumbler Version 0.4.0
# $Format: wi-scan summary with extensions
# Latitude	Longitude	( SSID )	Type	( BSSID )	Time (GMT)	[ SNR Sig Noise ]	# ( Name )	Flags	Channelbits	BcnIntvl	DataRate	LastChannel
# $DateGMT: 2026-10-24
N 40.1200000	W 100.3400000	( StumbleNet )	BSS	( 00:06:25:d7:ab:4c )	23:59:58 (GMT)	[ 30 79 49 ]	# (  )	0011	0040	100	110	6
N 40.1210000	W 100.3410000	( OpenStumble )	BSS	( 00:06:25:d7:ab:4d )	00:00:05 (GMT)	[ 20 69 49 ]	# (  )	0001	0002	100	110	1
"""

GPX = """<?xml version="1.0"?>
<gpx version="1.1" creator="inSSIDer" xmlns="http://www.topografix.com/GPX/1/1">
<wpt lat="40.1230" lon="-100.3430"><time>2026-10-24T12:00:00Z</time><name>GpxNet</name>
<extensions><MAC>00:EE:00:EE:00:01</MAC><SSID>GpxNet</SSID><RSSI>-66</RSSI><ChannelID>36</ChannelID><privacy>WPA2-Personal</privacy></extensions></wpt>
<wpt lat="40.1231" lon="-100.3431"><name>No mac here</name></wpt>
</gpx>
"""

KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<Placemark><name>KmlNet</name><description><![CDATA[BSSID: 00:FF:00:FF:00:01<br>RSSI: -71<br>Channel: 11<br>Encryption: WEP]]></description>
<TimeStamp><when>2026-10-24T13:00:00Z</when></TimeStamp><Point><coordinates>-100.3440,40.1240,0</coordinates></Point></Placemark>
</Document></kml>
"""


def ns1(path, version=12):
    """A NetStumbler .ns1 with two access points, written field by field after the published layout."""
    def filetime(epoch):
        return int((epoch + 11644473600) * 1e7)
    out = bytearray(b"NetS" + struct.pack("<II", version, 2))
    for k, (ssid, flags, ies) in enumerate(((b"NsWpa2", 0x0011, bytes([48, 2, 1, 0])), (b"NsWep", 0x0011, b""))):
        out += bytes([len(ssid)]) + ssid + bytes([0, 0x0f, 0xb5, 0, 0, k + 1])
        out += struct.pack("<iiiII", -45, -95, 50, flags, 100)
        out += struct.pack("<QQ", filetime(T0 + 30000), filetime(T0 + 30060))
        out += struct.pack("<dd", 40.125, -100.345)
        out += struct.pack("<I", 2)
        for j in range(2):
            out += struct.pack("<Qiii", filetime(T0 + 30000 + j * 10), -50 - j, -95, 1)
            out += struct.pack("<dddIdddd", 40.125 + j * 0.001, -100.345, 40.0, 7, 0.0, 0.0, 0.0, 1.0)
        out += bytes([0])                                   # name
        out += struct.pack("<QII", 1 << 6, 6, 0)            # channels, last channel, ip
        out += struct.pack("<iiI", -80, -95, 540)           # min signal, max noise, data rate
        out += struct.pack("<II", 0, 0)                     # ip subnet, mask
        out += struct.pack("<I", 0)                         # ap flags
        out += struct.pack("<I", len(ies)) + ies
    Path(path).write_bytes(bytes(out))
    return path


def apple(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE WifiLocation (MAC TEXT, Timestamp FLOAT, Latitude FLOAT, Longitude FLOAT, "
                "HorizontalAccuracy FLOAT)")
    con.execute("INSERT INTO WifiLocation VALUES ('0:1a:2b:3c:4d:5e', ?, 40.12, -100.34, 30)", (T0 - 978307200,))
    con.commit()
    con.close()
    return path


def generic_csv(path):
    Path(path).write_text("Timestamp,BSSID,ESSID,Signal,Channel,Security,Lat,Lng\n"
                          "2026-10-24T14:00:00Z,00-12-34-56-78-9A,Marauder,-58,6,WPA2,40.126,-100.346\n"
                          "2026-10-24T14:00:01Z,00-12-34-56-78-9B,,-77,1,OPEN,0,0\n")
    return path


def jsonl(path):
    Path(path).write_text(json.dumps({"bssid": "00:77:77:77:77:01", "ssid": "JsonNet", "rssi": -61,
                                      "gps": {"lat": 40.127, "lon": -100.347}, "time": int(T0) + 40000}) + "\n")
    return path


def zipped(path, files):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path
