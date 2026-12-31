"""Explicit MeshCore transmit configuration; never opens hardware."""
import json
from pathlib import Path
import tempfile
import unittest

import control


class TransmitConfigurationTests(unittest.TestCase):
    def test_opt_in_is_protocol_specific_and_simulation_stays_receive_only(self):
        cfg = json.loads((control.HERE / "bridge.example.json").read_text())
        cfg.update(tx_enabled=True, hardware_reviewed=True, region="US", usb_device="/dev/bus/usb/001/002")
        cfg["meshcore"].update(frequency=915000000, bandwidth=62500, spreading_factor=7, coding_rate=5, tx_power=10)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bridge.json"
            path.write_text(json.dumps(cfg))
            for protocol in (None, "meshtastic"):
                with self.assertRaises(ValueError):
                    control.load_config(path, protocol)
            loaded = control.load_config(path, "meshcore")
            self.assertEqual(control.validate_hardware(loaded, "meshcore"), cfg["usb_device"])
            with self.assertRaises(ValueError):
                control.validate_hardware(loaded, "meshtastic")
            with self.assertRaisesRegex(ValueError, "Simulation"):
                control.command("meshcore", loaded, path, Path(directory), False)

    def test_tx_power_requires_explicit_integer_within_board_limit(self):
        cfg = json.loads((control.HERE / "bridge.example.json").read_text())
        cfg.update(tx_enabled=True, hardware_reviewed=True, region="US", usb_device="/dev/bus/usb/001/002")
        cfg["meshcore"].update(frequency=915000000, bandwidth=62500, spreading_factor=7, coding_rate=5)
        for value in (None, True, -1, 23, 10.5, "10"):
            cfg["meshcore"]["tx_power"] = value
            with self.assertRaisesRegex(ValueError, "tx_power"):
                control.validate_hardware(cfg, "meshcore")


if __name__ == "__main__":
    unittest.main()
