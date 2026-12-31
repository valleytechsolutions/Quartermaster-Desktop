"""Initialize meshtasticd without RF, then retain its saved radio preferences.

New state starts receive-only through the official Python API and a simulator.
Complete saved state is validated and reused without rewriting the user's TX
choice, channel or modulation settings before the physical backend opens USB.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def command(state, simulate, hwid=None):
    args = ["meshtasticd", "--fsdir=" + str(state), "--config=/app/meshtastic%s.yaml" % ("-sim" if simulate else "")]
    if hwid is not None:
        args.append("--hwid=" + hwid)
    return args + (["--sim"] if simulate else [])


def identity_mac(state):
    """Keep bootstrap and the physical daemon on the same persistent identity."""
    from meshtastic.protobuf import deviceonly_pb2

    state = Path(state)
    saved = None
    device_path = state / "prefs/device.proto"
    if device_path.exists():
        if not 0 < device_path.stat().st_size <= 65536:
            raise ValueError("Invalid existing device state; identity will not be replaced.")
        device = deviceonly_pb2.DeviceState()
        device.ParseFromString(device_path.read_bytes())
        saved = bytes(device.owner.macaddr).hex()
        if not re.fullmatch(r"[0-9a-f]{12}", saved) or int(saved, 16) == 0:
            raise ValueError("Existing device has no valid MAC; restore its identity before starting.")
    path = state / "identity.mac"
    if not path.exists():
        mac = bytearray(os.urandom(6))
        mac[0] = (mac[0] & 0xfc) | 2
        try:
            with path.open("x", encoding="ascii") as stream:
                os.chmod(path, 0o600)
                stream.write(saved or mac.hex())
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
    if path.stat().st_size != 12:
        raise ValueError("Invalid saved MAC identity; it will not be regenerated.")
    hwid = path.read_text(encoding="ascii")
    if (not re.fullmatch(r"[0-9a-f]{12}", hwid) or int(hwid, 16) == 0 or
            (saved is not None and saved != hwid)):
        raise ValueError("Saved MAC identity differs from device state; restore the matching identity.")
    return hwid


def verify_saved(state, region, *, require_tx_disabled=True, hwid=None):
    from meshtastic.protobuf import deviceonly_pb2, localonly_pb2

    path = Path(state) / "prefs/config.proto"
    if not path.is_file() or path.stat().st_size > 65536:
        raise RuntimeError("Simulator did not persist a bounded configuration; hardware start refused.")
    config = localonly_pb2.LocalConfig()
    config.ParseFromString(path.read_bytes())
    if (not config.HasField("lora") or config.lora.region != region or
            (require_tx_disabled and config.lora.tx_enabled)):
        raise RuntimeError("Persisted region/TX settings differ from the expected startup settings.")
    device_path = Path(state) / "prefs/device.proto"
    if not device_path.is_file() or device_path.stat().st_size > 65536:
        raise RuntimeError("Missing device identity state; hardware start refused.")
    device = deviceonly_pb2.DeviceState()
    device.ParseFromString(device_path.read_bytes())
    if not config.version or device.version != config.version:
        raise RuntimeError("Device/config version mismatch; hardware start refused.")
    if hwid is not None and bytes(device.owner.macaddr).hex() != hwid:
        raise RuntimeError("Saved radio identity does not match; hardware start refused.")
    return config


def prepare_state(state, region, *, simulate=False):
    """Return (persistent identity, TX preference) without overwriting existing radio state."""
    state = Path(state)
    prefs = state / "prefs"
    config_path, device_path = prefs / "config.proto", prefs / "device.proto"
    if prefs.exists() and not prefs.is_dir():
        raise ValueError("Saved preferences are not a directory; restore the existing state before starting.")
    present = (config_path.exists(), device_path.exists())
    if any(present) != all(present) or (not any(present) and prefs.exists() and any(prefs.iterdir())):
        raise ValueError("Incomplete saved radio state; restore matching config and device preferences before starting.")
    saved = None
    if all(present):
        # Validate before identity_mac may adopt a legacy identity into identity.mac.
        # A changed reviewed region is not permission to silently retune saved state.
        saved = verify_saved(state, region, require_tx_disabled=False)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    hwid = identity_mac(state)
    if saved is not None:
        verify_saved(state, region, require_tx_disabled=False, hwid=hwid)
    if saved is None or simulate:
        # The controller uses separate simulation state. Simulation is always
        # TX-disabled and the command still uses --sim, so it never opens USB.
        initialize(state, region, hwid)
        saved = verify_saved(state, region, hwid=hwid)
    return hwid, bool(saved.lora.tx_enabled)


def initialize(state, region, hwid=None):
    from meshtastic.mesh_interface import MeshInterface
    from meshtastic.tcp_interface import TCPInterface

    # Keep bootstrap diagnostics in the container's bounded log instead of
    # hiding the native daemon's reason for an early startup failure.
    process = subprocess.Popen(command(state, True, hwid), stdout=sys.stdout, stderr=sys.stderr)
    interface = None
    try:
        end = time.monotonic() + 45
        while time.monotonic() < end:
            if process.poll() is not None:
                raise RuntimeError("meshtasticd simulator exited before initialization.")
            try:
                # Retain ownership before the handshake starts, including if a
                # stop signal interrupts it. The pinned API reports handshake
                # and config timeouts as MeshInterfaceError, not TimeoutError.
                interface = TCPInterface(hostname="127.0.0.1", portNumber=4403, connectNow=False, timeout=5)
                interface.connect()
                interface.waitForConfig()
                break
            except (OSError, TimeoutError, MeshInterface.MeshInterfaceError):
                if interface is not None:
                    interface.close()
                    interface = None
                time.sleep(0.5)
        if interface is None:
            raise RuntimeError("Timed out waiting for local simulator API.")
        node = interface.localNode
        node.localConfig.lora.region = region
        node.localConfig.lora.tx_enabled = False
        node.writeConfig("lora")
        # Firmware enables TX when region first changes from UNSET, even when
        # the same message asks for TX=false. Confirm region in this no-radio
        # simulator first, then make a separate TX=false write.
        end = time.monotonic() + 15
        while True:
            try:
                verify_saved(state, region, require_tx_disabled=False, hwid=hwid)
                break
            except (OSError, RuntimeError, ValueError):
                if time.monotonic() >= end:
                    raise RuntimeError("Could not verify durable region settings.") from None
                time.sleep(0.2)
        node.localConfig.lora.tx_enabled = False
        node.writeConfig("lora")
        # Wait for the daemon's atomic persisted update; no radio exists here.
        end = time.monotonic() + 15
        while True:
            try:
                verify_saved(state, region, hwid=hwid)
                break
            except (OSError, RuntimeError, ValueError):
                if time.monotonic() >= end:
                    raise RuntimeError("Could not verify durable TX=false settings.") from None
                time.sleep(0.2)
    finally:
        try:
            if interface:
                interface.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    verify_saved(state, region, hwid=hwid)


def main(args):
    from meshtastic.protobuf import config_pb2

    cfg = json.loads(args.config.read_text())
    if cfg.get("tx_enabled") is not False:
        raise ValueError("This starter requires tx_enabled=false.")
    region_name = "UNSET" if args.simulate else cfg.get("region", "UNSET")
    region = config_pb2.Config.LoRaConfig.RegionCode.Value(region_name)
    if not args.simulate and (cfg.get("hardware_reviewed") is not True or region_name == "UNSET"):
        raise ValueError("Review hardware and set region before physical start.")
    hwid, transmit = prepare_state(args.state, region, simulate=args.simulate)
    print("Meshtastic ready: TX %s; region %s; %s" % (
        "enabled (saved)" if transmit else "disabled", region_name,
        "NO RADIO" if args.simulate else "saved radio preferences"), flush=True)
    os.execvp("meshtasticd", command(args.state, args.simulate, hwid))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--simulate", action="store_true")
    logging.basicConfig(level=logging.ERROR)
    # Docker's stop signal must cancel bootstrap; the container then owns no USB.
    def terminate(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    main(parser.parse_args())
