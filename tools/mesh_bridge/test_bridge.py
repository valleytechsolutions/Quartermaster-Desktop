"""No RF tests. Optional dependencies run the real upstream companion/protobuf APIs."""
import asyncio
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import control
import meshcore_host
import meshtastic_host


def config():
    return json.loads((control.HERE / "bridge.example.json").read_text())


class ControllerTests(unittest.TestCase):
    def test_meshtastic_bootstrap_explicitly_selects_simulator(self):
        self.assertIn("--sim", meshtastic_host.command("/state", True))
        self.assertNotIn("--sim", meshtastic_host.command("/state", False))

    def test_current_docker_missing_container_error_is_handled(self):
        with patch.object(control, "run", return_value=subprocess.CompletedProcess([], 1, "[]\n", "error: no such object: quartermaster-mesh-radio\n")):
            self.assertIsNone(control.inspect_container())
        with patch.object(control, "run", return_value=subprocess.CompletedProcess([], 1, "", "permission denied")):
            with self.assertRaises(ValueError):
                control.inspect_container()

    def test_blank_product_requires_reviewed_profile_and_exact_serial(self):
        cfg = config()
        with self.assertRaises(ValueError):
            control.check_board_identity(cfg, "", "example-stick")
        cfg.update(hardware_reviewed=True, board_profile="elecrow-meshstick-sx1262", usb_serial="example-stick")
        control.check_board_identity(cfg, "", "example-stick")
        with self.assertRaises(ValueError):
            control.check_board_identity(cfg, "", "other-stick")
        cfg["usb_serial"] = ""
        with self.assertRaises(ValueError):
            control.check_board_identity(cfg, "", "")
        control.check_board_identity(cfg, "Elecrow MeshStick", "example-stick")

    def test_simulation_never_maps_usb_and_only_publishes_loopback(self):
        for protocol, port in control.PORTS.items():
            cmd = control.command(protocol, config(), Path("/tmp/cfg"), Path("/tmp/state"), False)
            self.assertNotIn("--device", cmd)
            self.assertNotIn("--privileged", cmd)
            self.assertEqual(cmd[cmd.index("--publish") + 1], "127.0.0.1:%s:%s" % (port, port))
            self.assertEqual(cmd[cmd.index("--restart") + 1], "no")
            self.assertIn("--simulate", cmd)
            self.assertIn("quartermaster-mesh-%s:local" % protocol, cmd)
            self.assertIn("unix:///var/run/docker.sock", cmd)

    def test_default_config_cannot_open_physical_radio(self):
        for protocol in control.PORTS:
            with self.assertRaisesRegex(ValueError, "Review board"):
                control.command(protocol, config(), "/tmp/cfg", "/tmp/state", True)

    def test_hardware_maps_only_one_exact_usb_path(self):
        cfg = config()
        cfg.update(hardware_reviewed=True, region="US", usb_device="/dev/bus/usb/001/002")
        cmd = control.command("meshtastic", cfg, "/tmp/cfg", "/tmp/state", True)
        self.assertEqual(cmd.count("--device"), 1)
        self.assertEqual(cmd[cmd.index("--device") + 1], "/dev/bus/usb/001/002:/dev/bus/usb/001/002:rw")
        self.assertNotIn("--simulate", cmd)
        with self.assertRaisesRegex(ValueError, "Set and review"):
            control.command("meshcore", cfg, "/tmp/cfg", "/tmp/state", True)

    def test_no_broad_device_mapping_or_null_radio_preset(self):
        cfg = config()
        cfg.update(hardware_reviewed=True, region="US", usb_device="/dev/bus/usb")
        with self.assertRaises(ValueError):
            control.validate_hardware(cfg, "meshtastic")
        cfg["usb_device"] = "/dev/bus/usb/001/002"
        cfg["meshcore"].update(frequency=915000000, bandwidth=62500, spreading_factor=8, coding_rate=8)
        self.assertEqual(control.validate_hardware(cfg, "meshcore"), cfg["usb_device"])
        cfg["meshcore"]["frequency"] = True
        with self.assertRaises(ValueError):
            control.validate_hardware(cfg, "meshcore")

    def test_prepare_preserves_existing_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            control.main(["prepare", "--directory", directory])
            path = Path(directory) / "bridge.json"
            self.assertFalse(json.loads(path.read_text())["tx_enabled"])
            path.write_text('{"custom": true}')
            control.main(["prepare", "--directory", directory])
            self.assertEqual(path.read_text(), '{"custom": true}')

    def test_tx_true_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "cfg.json"
            p.write_text('{"tx_enabled": true}')
            with self.assertRaises(ValueError):
                control.load_config(p)

    def test_older_docker_rejected(self):
        with patch.object(control.sys, "platform", "linux"), patch.object(control, "run") as runner:
            runner.return_value.stdout = "27.5.1"
            with self.assertRaisesRegex(ValueError, "28.0.0"):
                control.docker_check()
            runner.return_value.stdout = "28.0.0"
            control.docker_check()

    def test_unrelated_named_container_is_never_stopped(self):
        item = {"Config": {"Labels": {}}, "State": {"Running": True}}
        with patch.object(control, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps([item]), "")) as runner:
            with self.assertRaisesRegex(ValueError, "unrelated"):
                control.stop()
            self.assertEqual(runner.call_count, 1)

    def test_stop_waits_for_exit_before_remove(self):
        running = {"State": {"Running": True}}
        with patch.object(control, "inspect_container", side_effect=[running, running]), patch.object(control, "run") as runner:
            with self.assertRaisesRegex(ValueError, "still running"):
                control.stop()
            self.assertEqual(runner.call_args.args[0], control.DOCKER + ["stop", "--time", "20", control.NAME])
            self.assertFalse(any("rm" in call.args[0] for call in runner.call_args_list))

    def test_unowned_or_wildcard_network_is_rejected(self):
        network = {"Driver": "bridge", "Internal": False, "Labels": {"org.quartermaster.mesh-bridge": "1"}}
        with patch.object(control, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps([network]), "")):
            with self.assertRaisesRegex(ValueError, "local-only"):
                control.network()
        network["Options"] = {"com.docker.network.bridge.host_binding_ipv4": "127.0.0.1"}
        with patch.object(control, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps([network]), "")):
            control.network()

    def test_corrupt_identity_is_not_silently_regenerated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.seed"
            first = meshcore_host.identity_seed(path)
            self.assertEqual(meshcore_host.identity_seed(path), first)
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                meshcore_host.identity_seed(path)
            self.assertEqual(path.read_bytes(), b"bad")


@unittest.skipUnless(importlib.util.find_spec("openhop_core"), "optional pinned OpenHop package is not installed")
class CompanionTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_framed_handshake_and_transmit_rejection(self):
        from openhop_core.companion import constants as codes
        with tempfile.TemporaryDirectory() as directory:
            bridge, server = meshcore_host.make_server(directory, port=0)
            await bridge.start()
            await server.start()
            writer = None
            try:
                self.assertEqual(server._server.sockets[0].getsockname()[0], "127.0.0.1")
                reader, writer = await asyncio.open_connection(*server._server.sockets[0].getsockname()[:2])

                async def exchange(payload):
                    writer.write(b"<" + len(payload).to_bytes(2, "little") + payload)
                    await writer.drain()
                    header = await asyncio.wait_for(reader.readexactly(3), 2)
                    self.assertEqual(header[:1], b">")
                    return await asyncio.wait_for(reader.readexactly(int.from_bytes(header[1:], "little")), 2)

                response = await exchange(bytes([codes.CMD_DEVICE_QUERY, 14]))
                self.assertEqual(response[0], codes.RESP_CODE_DEVICE_INFO)
                response = await exchange(bytes([codes.CMD_SEND_SELF_ADVERT, 1]))
                self.assertEqual(response, bytes([codes.RESP_CODE_ERR, codes.ERR_CODE_UNSUPPORTED_CMD]))
                response = await exchange(bytes([codes.CMD_EXPORT_PRIVATE_KEY]))
                self.assertEqual(response, bytes([codes.RESP_CODE_ERR, codes.ERR_CODE_UNSUPPORTED_CMD]))
                self.assertFalse(await bridge._packet_injector(object()))
            finally:
                if writer:
                    writer.close()
                    await writer.wait_closed()
                await server.stop()
                await bridge.stop()

    async def test_simulated_serve_never_constructs_hardware(self):
        with tempfile.TemporaryDirectory() as directory:
            stop = asyncio.Event()
            stop.set()
            with patch.object(meshcore_host, "make_radio", side_effect=AssertionError("opened USB")):
                await meshcore_host.serve(config(), directory, simulate=True, port=0, stop_event=stop)

    async def test_failed_radio_start_releases_all_resources(self):
        class Resource:
            def __init__(self):
                self.closed = False

            def cleanup(self):
                self.closed = True

            close = cleanup
            cleanup_all = cleanup

        radio, spi, gpio = Resource(), Resource(), Resource()
        radio.begin = lambda: False
        cfg = config()
        cfg.update(hardware_reviewed=True, region="US")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(meshcore_host, "make_radio", return_value=(radio, spi, gpio)):
                with self.assertRaisesRegex(RuntimeError, "initialization failed"):
                    await meshcore_host.serve(cfg, directory, simulate=False, port=0)
        self.assertTrue(all(item.closed for item in (radio, spi, gpio)))

    async def test_meshcore_mode_uses_synchronous_bounded_rx_callback(self):
        class Radio:
            def begin(self):
                return True

            def set_rx_callback(self, callback):
                self.callback = callback
                # The real upstream IRQ loop calls this synchronously, without await.
                self.result = callback(b"invalid")

            def get_last_rssi(self):
                return -60

            def get_last_snr(self):
                return 5.25

            def cleanup(self):
                pass

            close = cleanup
            cleanup_all = cleanup

        radio = Radio()
        cfg = config()
        cfg.update(hardware_reviewed=True, region="US")
        with tempfile.TemporaryDirectory() as directory:
            stop = asyncio.Event()
            stop.set()
            with patch.object(meshcore_host, "make_radio", return_value=(radio, radio, radio)):
                await meshcore_host.serve(cfg, directory, simulate=False, port=0, stop_event=stop)
        self.assertIsNone(radio.result)


@unittest.skipUnless(importlib.util.find_spec("meshtastic"), "optional pinned Meshtastic package is not installed")
class MeshtasticTests(unittest.TestCase):
    def test_bootstrap_preserves_existing_hardware_identity_across_restarts(self):
        from meshtastic.protobuf import deviceonly_pb2
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "prefs"
            prefs.mkdir()
            device = deviceonly_pb2.DeviceState(version=24)
            device.owner.macaddr = bytes.fromhex("021122334455")
            (prefs / "device.proto").write_bytes(device.SerializeToString())
            hwid = meshtastic_host.identity_mac(directory)
            self.assertEqual(hwid, "021122334455")
            self.assertEqual(meshtastic_host.identity_mac(directory), hwid)
            for simulate in (True, False):
                self.assertIn("--hwid=" + hwid, meshtastic_host.command(directory, simulate, hwid))
            (Path(directory) / "identity.mac").write_text("021122334456")
            with self.assertRaisesRegex(ValueError, "differs"):
                meshtastic_host.identity_mac(directory)

    def test_new_identity_persists_and_corrupt_state_is_not_regenerated(self):
        with tempfile.TemporaryDirectory() as directory:
            hwid = meshtastic_host.identity_mac(directory)
            self.assertEqual(len(bytes.fromhex(hwid)), 6)
            self.assertEqual(int(hwid[:2], 16) & 3, 2)
            self.assertEqual(meshtastic_host.identity_mac(directory), hwid)
            (Path(directory) / "identity.mac").write_text("corrupt")
            with self.assertRaisesRegex(ValueError, "Invalid saved"):
                meshtastic_host.identity_mac(directory)

    def test_first_region_selection_reenables_tx_then_requires_second_write(self):
        from meshtastic.protobuf import deviceonly_pb2, localonly_pb2
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "prefs"
            prefs.mkdir()
            cfg = localonly_pb2.LocalConfig(version=24)
            old_region, stored_tx = [0], []

            def write(_section):
                persisted = localonly_pb2.LocalConfig()
                persisted.CopyFrom(cfg)
                if old_region[0] == 0 and persisted.lora.region != 0:
                    persisted.lora.tx_enabled = True  # Firmware's first-region behavior.
                old_region[0] = persisted.lora.region
                stored_tx.append(persisted.lora.tx_enabled)
                (prefs / "config.proto").write_bytes(persisted.SerializeToString())
                (prefs / "device.proto").write_bytes(deviceonly_pb2.DeviceState(version=24).SerializeToString())

            interface = SimpleNamespace(localNode=SimpleNamespace(localConfig=cfg, writeConfig=write),
                                        connect=lambda: None, waitForConfig=lambda: None, close=lambda: None)
            process = Mock()
            process.poll.return_value = None
            with patch("meshtastic.tcp_interface.TCPInterface", return_value=interface), patch.object(
                    meshtastic_host.subprocess, "Popen", return_value=process):
                meshtastic_host.initialize(directory, 1)
            self.assertEqual(stored_tx, [True, False])
            meshtastic_host.verify_saved(directory, 1)
            process.terminate.assert_called_once()

    def test_pinned_handshake_and_config_timeouts_close_each_attempt_before_retry(self):
        from meshtastic.mesh_interface import MeshInterface
        failed_connect, failed_config, good = Mock(), Mock(), Mock()
        failed_connect.connect.side_effect = MeshInterface.MeshInterfaceError("Connection handshake timed out")
        failed_config.waitForConfig.side_effect = MeshInterface.MeshInterfaceError("Interface config timed out")
        attempts = [failed_connect, failed_config, good]
        process = Mock()
        process.poll.return_value = None
        closed = []
        failed_connect.close.side_effect = lambda: closed.append("connect")
        failed_config.close.side_effect = lambda: closed.append("config")
        good.close.side_effect = lambda: closed.append("good")

        def interface(**kwargs):
            self.assertFalse(kwargs["connectNow"])
            index = 3 - len(attempts)
            self.assertEqual(len(closed), index)
            return attempts.pop(0)

        with patch("meshtastic.tcp_interface.TCPInterface", side_effect=interface) as constructor, \
                patch.object(meshtastic_host.subprocess, "Popen", return_value=process), \
                patch.object(meshtastic_host, "verify_saved"), patch.object(meshtastic_host.time, "sleep"):
            meshtastic_host.initialize("unused", 1)
        self.assertEqual(constructor.call_count, 3)
        self.assertEqual(closed, ["connect", "config", "good"])
        failed_connect.waitForConfig.assert_not_called()
        good.localNode.writeConfig.assert_has_calls([unittest.mock.call("lora"), unittest.mock.call("lora")])
        process.terminate.assert_called_once()

    def test_stop_during_bootstrap_handshake_closes_client_and_simulator(self):
        interface = Mock()
        interface.connect.side_effect = KeyboardInterrupt()
        process = Mock()
        process.poll.return_value = None
        with patch("meshtastic.tcp_interface.TCPInterface", return_value=interface), \
                patch.object(meshtastic_host.subprocess, "Popen", return_value=process):
            with self.assertRaises(KeyboardInterrupt):
                meshtastic_host.initialize("unused", 1)
        interface.close.assert_called_once()
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=10)

    def test_persisted_tx_and_region_must_match_before_radio(self):
        from meshtastic.protobuf import deviceonly_pb2, localonly_pb2
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "prefs"
            prefs.mkdir()
            cfg = localonly_pb2.LocalConfig()
            cfg.version = 24
            cfg.lora.region = 0
            cfg.lora.tx_enabled = False
            (prefs / "config.proto").write_bytes(cfg.SerializeToString())
            device = deviceonly_pb2.DeviceState(version=24)
            (prefs / "device.proto").write_bytes(device.SerializeToString())
            meshtastic_host.verify_saved(directory, 0)
            with self.assertRaises(RuntimeError):
                meshtastic_host.verify_saved(directory, 1)
            cfg.lora.tx_enabled = True
            (prefs / "config.proto").write_bytes(cfg.SerializeToString())
            with self.assertRaises(RuntimeError):
                meshtastic_host.verify_saved(directory, 0)
            cfg.lora.tx_enabled = False
            (prefs / "config.proto").write_bytes(cfg.SerializeToString())
            device.version = 23
            (prefs / "device.proto").write_bytes(device.SerializeToString())
            with self.assertRaisesRegex(RuntimeError, "version mismatch"):
                meshtastic_host.verify_saved(directory, 0)


if __name__ == "__main__":
    unittest.main()
