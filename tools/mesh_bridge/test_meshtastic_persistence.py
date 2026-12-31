"""Independent persisted-radio policy checks. No daemon, socket or hardware runs."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import meshtastic_host as host


MAC = "021122334455"


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in Path(root).rglob("*") if path.is_file()}


@unittest.skipUnless(importlib.util.find_spec("meshtastic"), "optional pinned Meshtastic package is not installed")
class SavedRadioPolicyTests(unittest.TestCase):
    def saved(self, root, *, tx=True, region=1, marker=True):
        from meshtastic.protobuf import deviceonly_pb2, localonly_pb2

        prefs = Path(root) / "prefs"
        prefs.mkdir(parents=True, exist_ok=True)
        config = localonly_pb2.LocalConfig(version=24)
        config.lora.region = region
        config.lora.tx_enabled = tx
        config.lora.use_preset = False
        config.lora.bandwidth = 125
        config.lora.spread_factor = 9
        config.lora.coding_rate = 8
        config.lora.frequency_offset = 0.25
        config.lora.override_frequency = 915.375
        config.lora.tx_power = 13
        config.lora.hop_limit = 5
        config.lora.channel_num = 7
        config.device.node_info_broadcast_secs = 12345
        config.position.position_broadcast_secs = 321
        device = deviceonly_pb2.DeviceState(version=24)
        device.owner.macaddr = bytes.fromhex(MAC)
        device.owner.long_name = "Synthetic saved receiver"
        device.owner.short_name = "QA"
        (prefs / "config.proto").write_bytes(config.SerializeToString())
        (prefs / "device.proto").write_bytes(device.SerializeToString())
        if marker:
            (Path(root) / "identity.mac").write_text(MAC, encoding="ascii")
        return config, device

    def simulator(self, root, config):
        """Fake the upstream API and its atomic persistence, including first-region TX enable."""
        from meshtastic.protobuf import deviceonly_pb2, localonly_pb2

        old_region = [config.lora.region]
        writes = []

        def write(section):
            self.assertEqual(section, "lora")
            persisted = localonly_pb2.LocalConfig()
            persisted.CopyFrom(config)
            if old_region[0] == 0 and persisted.lora.region != 0:
                persisted.lora.tx_enabled = True
            old_region[0] = persisted.lora.region
            writes.append((persisted.lora.region, persisted.lora.tx_enabled))
            prefs = Path(root) / "prefs"
            prefs.mkdir(exist_ok=True)
            (prefs / "config.proto").write_bytes(persisted.SerializeToString())
            device_path = prefs / "device.proto"
            device = deviceonly_pb2.DeviceState()
            if device_path.exists():
                device.ParseFromString(device_path.read_bytes())
            else:
                device.version = config.version
                device.owner.macaddr = bytes.fromhex((Path(root) / "identity.mac").read_text())
            device_path.write_bytes(device.SerializeToString())

        interface = SimpleNamespace(localNode=SimpleNamespace(localConfig=config, writeConfig=write),
                                    connect=Mock(), waitForConfig=Mock(), close=Mock())
        process = Mock()
        process.poll.return_value = None
        return interface, process, writes

    def test_first_setup_runs_only_simulator_and_finishes_receive_only(self):
        from meshtastic.protobuf import localonly_pb2

        with tempfile.TemporaryDirectory() as directory:
            config = localonly_pb2.LocalConfig(version=24)
            interface, process, writes = self.simulator(directory, config)
            with patch("meshtastic.tcp_interface.TCPInterface", return_value=interface), \
                    patch.object(host.subprocess, "Popen", return_value=process) as spawn:
                hwid, tx = host.prepare_state(directory, 1)
            self.assertFalse(tx)
            self.assertEqual(writes, [(1, True), (1, False)])
            self.assertIn("--sim", spawn.call_args.args[0])
            self.assertIn("--config=/app/meshtastic-sim.yaml", spawn.call_args.args[0])
            self.assertIn("--hwid=" + hwid, spawn.call_args.args[0])
            self.assertEqual((Path(directory) / "identity.mac").read_text(), hwid)
            self.assertFalse(host.verify_saved(directory, 1, hwid=hwid).lora.tx_enabled)
            interface.close.assert_called_once()
            process.terminate.assert_called_once()

    def test_complete_state_preserves_both_tx_policies_and_custom_settings_without_bootstrap(self):
        for tx in (True, False):
            with self.subTest(tx=tx), tempfile.TemporaryDirectory() as directory:
                self.saved(directory, tx=tx, region=3)
                before = snapshot(directory)
                with patch.object(host, "initialize") as initialize:
                    self.assertEqual(host.prepare_state(directory, 3), (MAC, tx))
                initialize.assert_not_called()
                self.assertEqual(snapshot(directory), before)
                restored = host.verify_saved(directory, 3, require_tx_disabled=False, hwid=MAC)
                self.assertEqual(restored.lora.tx_enabled, tx)
                self.assertFalse(restored.lora.use_preset)
                self.assertEqual((restored.lora.bandwidth, restored.lora.spread_factor, restored.lora.coding_rate),
                                 (125, 9, 8))
                self.assertAlmostEqual(restored.lora.override_frequency, 915.375)

    def test_each_restart_uses_latest_persisted_tx_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            config, _ = self.saved(directory, tx=False)
            with patch.object(host, "initialize") as initialize:
                for latest in (False, True, False, True):
                    config.lora.tx_enabled = latest
                    path = Path(directory) / "prefs/config.proto"
                    path.write_bytes(config.SerializeToString())
                    before = path.read_bytes()
                    self.assertEqual(host.prepare_state(directory, 1), (MAC, latest))
                    self.assertEqual(path.read_bytes(), before)
            initialize.assert_not_called()

    def test_legacy_complete_state_adopts_its_existing_identity_without_changing_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            self.saved(directory, marker=False)
            before = snapshot(directory)
            with patch.object(host, "initialize") as initialize:
                self.assertEqual(host.prepare_state(directory, 1), (MAC, True))
            initialize.assert_not_called()
            self.assertEqual(snapshot(directory), dict(before, **{"identity.mac": MAC.encode("ascii")}))

    def test_partial_or_orphaned_preferences_refuse_before_identity_or_simulator_writes(self):
        cases = ("config.proto", "device.proto", "channels.proto", "module.proto")
        for retained in cases:
            with self.subTest(retained=retained), tempfile.TemporaryDirectory() as directory:
                self.saved(directory, marker=False)
                prefs = Path(directory) / "prefs"
                for path in prefs.iterdir():
                    if path.name != retained:
                        path.unlink()
                if not (prefs / retained).exists():
                    (prefs / retained).write_bytes(b"saved partial preferences")
                before = snapshot(directory)
                with patch.object(host, "identity_mac") as identity, patch.object(host, "initialize") as initialize:
                    with self.assertRaises((ValueError, RuntimeError)):
                        host.prepare_state(directory, 1)
                identity.assert_not_called()
                initialize.assert_not_called()
                self.assertEqual(snapshot(directory), before)

    def test_malformed_empty_and_oversized_state_refuses_without_replacing_any_bytes(self):
        from google.protobuf.message import DecodeError

        for filename in ("config.proto", "device.proto"):
            for bad in (b"", b"\x80", b"\0" * 65537):
                with self.subTest(filename=filename, length=len(bad)), tempfile.TemporaryDirectory() as directory:
                    self.saved(directory, marker=False)
                    (Path(directory) / "prefs" / filename).write_bytes(bad)
                    before = snapshot(directory)
                    with patch.object(host, "initialize") as initialize:
                        with self.assertRaises((ValueError, RuntimeError, DecodeError)):
                            host.prepare_state(directory, 1)
                    initialize.assert_not_called()
                    self.assertEqual(snapshot(directory), before)

    def test_missing_lora_region_mismatch_and_version_mismatch_preserve_state(self):
        for fault in ("lora", "region", "version"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                config, device = self.saved(directory, marker=False)
                if fault == "lora":
                    config.ClearField("lora")
                elif fault == "region":
                    config.lora.region = 3
                else:
                    device.version = config.version - 1
                (Path(directory) / "prefs/config.proto").write_bytes(config.SerializeToString())
                (Path(directory) / "prefs/device.proto").write_bytes(device.SerializeToString())
                before = snapshot(directory)
                with patch.object(host, "initialize") as initialize:
                    with self.assertRaises((ValueError, RuntimeError)):
                        host.prepare_state(directory, 1)
                initialize.assert_not_called()
                self.assertEqual(snapshot(directory), before)

    def test_conflicting_identity_or_missing_device_mac_is_not_regenerated(self):
        for fault in ("conflict", "invalid-marker", "missing-mac"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                _, device = self.saved(directory, marker=fault != "missing-mac")
                if fault == "conflict":
                    (Path(directory) / "identity.mac").write_text("021122334456", encoding="ascii")
                elif fault == "invalid-marker":
                    (Path(directory) / "identity.mac").write_text("corrupt", encoding="ascii")
                else:
                    device.owner.ClearField("macaddr")
                    (Path(directory) / "prefs/device.proto").write_bytes(device.SerializeToString())
                before = snapshot(directory)
                with patch.object(host, "initialize") as initialize:
                    with self.assertRaises((ValueError, RuntimeError)):
                        host.prepare_state(directory, 1)
                initialize.assert_not_called()
                self.assertEqual(snapshot(directory), before)

    def test_simulation_forces_tx_off_but_preserves_identity_region_and_custom_modulation(self):
        with tempfile.TemporaryDirectory() as directory:
            config, device = self.saved(directory, tx=True, region=3)
            expected = type(config)()
            expected.CopyFrom(config)
            expected.lora.tx_enabled = False
            interface, process, writes = self.simulator(directory, config)
            with patch("meshtastic.tcp_interface.TCPInterface", return_value=interface), \
                    patch.object(host.subprocess, "Popen", return_value=process) as spawn:
                self.assertEqual(host.prepare_state(directory, 3, simulate=True), (MAC, False))
            self.assertTrue(writes and all(region == 3 and tx is False for region, tx in writes))
            self.assertIn("--sim", spawn.call_args.args[0])
            self.assertIn("--hwid=" + MAC, spawn.call_args.args[0])
            self.assertEqual((Path(directory) / "prefs/config.proto").read_bytes(), expected.SerializeToString())
            self.assertEqual((Path(directory) / "prefs/device.proto").read_bytes(), device.SerializeToString())
            process.terminate.assert_called_once()

    def test_main_reports_saved_policy_and_never_launches_hardware_for_simulation(self):
        class Executed(Exception):
            pass

        for simulate, saved_tx in ((False, True), (False, False), (True, False)):
            with self.subTest(simulate=simulate, saved_tx=saved_tx), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                config = root / "bridge.json"
                config.write_text(json.dumps({"tx_enabled": False, "hardware_reviewed": True, "region": "US"}))
                args = SimpleNamespace(config=config, state=root / "state", simulate=simulate)
                output = io.StringIO()
                with patch.object(host, "prepare_state", return_value=(MAC, saved_tx)) as prepare, \
                        patch.object(host.os, "execvp", side_effect=Executed) as execute, \
                        contextlib.redirect_stdout(output):
                    with self.assertRaises(Executed):
                        host.main(args)
                prepare.assert_called_once_with(args.state, 0 if simulate else 1, simulate=simulate)
                binary, command = execute.call_args.args
                self.assertEqual(binary, "meshtasticd")
                self.assertEqual("--sim" in command, simulate)
                self.assertIn("--hwid=" + MAC, command)
                self.assertIn("tx enabled" if saved_tx else "tx disabled", output.getvalue().casefold())
                if simulate:
                    self.assertIn("no radio", output.getvalue().casefold())


if __name__ == "__main__":
    unittest.main()
