"""Optional Linux bridge controller. No hardware is opened by plan/check/build.

All Docker operations target the local Linux Unix socket, never a remote context.
One fixed container name and an advisory process lock serialize managed owners.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
NAME = "quartermaster-mesh-radio"
NETWORK = "quartermaster-mesh-local"
LABEL = "org.quartermaster.mesh-bridge=1"
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
PORTS = {"meshtastic": 4403, "meshcore": 5000}


def run(args, *, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True, timeout=90)


def load_config(path, protocol=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or
            not (data.get("tx_enabled") is False or
                 (protocol == "meshcore" and data.get("tx_enabled") is True))):
        raise ValueError("Meshtastic starts with tx_enabled=false and retains its saved radio choice; "
                         "only MeshCore accepts a bridge-level TX opt-in.")
    return data


def validate_hardware(cfg, protocol):
    if cfg.get("tx_enabled") is not False and not (protocol == "meshcore" and cfg.get("tx_enabled") is True):
        raise ValueError("This protocol must start with tx_enabled=false.")
    if cfg.get("hardware_reviewed") is not True or cfg.get("region", "UNSET") == "UNSET":
        raise ValueError("Review board/antenna/region first; hardware_reviewed is false or region is UNSET.")
    path = cfg.get("usb_device", "")
    if not re.fullmatch(r"/dev/bus/usb/\d{3}/\d{3}", path):
        raise ValueError("Set usb_device to the exact current /dev/bus/usb/BBB/DDD path.")
    if protocol == "meshcore":
        radio = cfg.get("meshcore", {})
        if cfg.get("tx_enabled") is True:
            power = radio.get("tx_power")
            if type(power) is not int or not 0 <= power <= 22:
                raise ValueError("Review meshcore.tx_power in dBm (0 to 22) before enabling TX.")
        for key, lo, hi in (("frequency", 150000000, 960000000), ("bandwidth", 7800, 500000),
                            ("spreading_factor", 5, 12), ("coding_rate", 5, 8), ("preamble_length", 8, 65535)):
            value = radio.get(key)
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError("Set and review MeshCore %s; no regional radio preset is assumed." % key)
    return path


def check_board_identity(cfg, product, actual_serial):
    expected = str(cfg.get("usb_serial") or "")
    if expected and actual_serial != expected:
        raise ValueError("USB serial changed; reselect the intended MeshStick.")
    if "MESHSTICK" in product.upper():
        return
    # Some Elecrow sticks expose an empty product string through USBIP. The
    # shared CH341 VID/PID alone is insufficient; require a reviewed board
    # profile and the exact previously selected serial in that case.
    if (cfg.get("hardware_reviewed") is True and
            cfg.get("board_profile") == "elecrow-meshstick-sx1262" and
            expected and actual_serial == expected):
        return
    raise ValueError("USB product does not identify MeshStick. Confirm its board profile and pin its USB serial.")


def check_usb(cfg):
    """Read sysfs identity; never opens a radio or detaches a kernel driver."""
    if os.geteuid() != 0:
        raise ValueError("Use sudo for a physical start so the external USB-owner check can inspect all processes.")
    path = Path(cfg["usb_device"])
    if not path.is_char_device():
        raise ValueError("USB device is not attached to this Linux distro at the configured path.")
    bus, address = (int(p) for p in path.parts[-2:])
    matches = []
    for dev in Path("/sys/bus/usb/devices").iterdir():
        try:
            if int((dev / "busnum").read_text()) != bus or int((dev / "devnum").read_text()) != address:
                continue
            if (dev / "idVendor").read_text().strip() != "1a86" or (dev / "idProduct").read_text().strip() != "5512":
                continue
            matches.append(dev)
        except (OSError, ValueError):
            continue
    if len(matches) != 1:
        raise ValueError("The selected USB path is not a uniquely identified CH341 1a86:5512.")
    dev = matches[0]
    product = (dev / "product").read_text().strip() if (dev / "product").exists() else ""
    serial = (dev / "serial").read_text().strip() if (dev / "serial").exists() else ""
    check_board_identity(cfg, product, serial)
    if not shutil.which("fuser"):
        raise ValueError("Install psmisc (fuser) for the external USB-owner check.")
    owner = run(["fuser", str(path)], check=False)
    if owner.returncode == 0 or owner.stdout.strip():
        raise ValueError("Another process owns the USB device. Stop it before switching protocols.")
    if owner.returncode != 1:
        raise ValueError("Could not verify external USB ownership.")


def docker_check():
    if sys.platform != "linux":
        raise ValueError("Run this controller inside the dedicated WSL2 Linux distro.")
    version = run(DOCKER + ["version", "--format", "{{.Server.Version}}"] ).stdout.strip()
    if not version or not version.split(".")[0].isdigit() or int(version.split(".")[0]) < 28:
        raise ValueError("Docker Engine 28.0.0+ is required for localhost publication isolation.")


def inspect_container():
    result = run(DOCKER + ["inspect", NAME], check=False)
    if result.returncode:
        error = result.stderr.casefold()
        if "no such object" in error or "no such container" in error:
            return None
        raise ValueError("Could not inspect the managed container; refusing an uncertain switch.")
    item = json.loads(result.stdout)[0]
    if item.get("Config", {}).get("Labels", {}).get("org.quartermaster.mesh-bridge") != "1":
        raise ValueError("Container name is used by an unrelated container; it will not be stopped.")
    return item


def stop():
    item = inspect_container()
    if item is None:
        return
    if item.get("State", {}).get("Running"):
        run(DOCKER + ["stop", "--time", "20", NAME])
    remaining = inspect_container()
    if remaining is None:
        return
    if remaining.get("State", {}).get("Running"):
        raise ValueError("The previous owner is still running; the next protocol was not started.")
    run(DOCKER + ["rm", NAME])


def network():
    found = run(DOCKER + ["network", "inspect", NETWORK], check=False)
    if found.returncode:
        if "not found" not in found.stderr:
            raise ValueError("Cannot inspect the dedicated bridge network.")
        run(DOCKER + ["network", "create", "--label", LABEL,
                      "--opt", "com.docker.network.bridge.host_binding_ipv4=127.0.0.1", NETWORK])
    else:
        data = json.loads(found.stdout)[0]
        if (data.get("Driver") != "bridge" or data.get("Internal") or data.get("EnableIPv6")
                or data.get("Labels", {}).get("org.quartermaster.mesh-bridge") != "1"
                or data.get("Options", {}).get("com.docker.network.bridge.host_binding_ipv4") != "127.0.0.1"):
            raise ValueError("Existing bridge network does not match the local-only managed configuration.")


def command(protocol, cfg, config_path, state, hardware):
    if not hardware and cfg.get("tx_enabled") is not False:
        raise ValueError("Simulation requires tx_enabled=false and never opens a radio.")
    port = PORTS[protocol]
    args = DOCKER + ["run", "--detach", "--name", NAME, "--label", LABEL, "--restart", "no",
                     "--network", NETWORK, "--publish", "127.0.0.1:%d:%d" % (port, port),
                     "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
                     "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                     "--log-opt", "max-size=5m", "--log-opt", "max-file=2",
                     "--mount", "type=bind,src=%s,dst=/state" % state,
                     "--mount", "type=bind,src=%s,dst=/config.json,readonly" % config_path]
    if hardware:
        path = validate_hardware(cfg, protocol)
        args += ["--device", "%s:%s:rw" % (path, path)]
    args += ["quartermaster-mesh-%s:local" % protocol, "--config", "/config.json", "--state", "/state"]
    if not hardware:
        args.append("--simulate")
    return args


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "plan", "check", "build", "start", "switch", "stop", "status"))
    parser.add_argument("protocol", nargs="?", choices=tuple(PORTS))
    parser.add_argument("--directory", type=Path, default=Path.home() / ".local/share/quartermaster-mesh-bridge")
    parser.add_argument("--hardware", action="store_true", help="explicit opt-in; omitted means no USB/simulation")
    args = parser.parse_args(argv)
    root = args.directory.expanduser().resolve()
    config_path = root / "bridge.json"
    if args.action == "prepare":
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not config_path.exists():
            shutil.copyfile(HERE / "bridge.example.json", config_path)
            config_path.chmod(0o600)
        print("Prepared %s; no packages installed, services started, USB opened, or radio transmitted." % config_path)
        return 0
    if args.action in ("plan", "start", "switch") and args.protocol is None:
        parser.error("select meshtastic or meshcore")
    if args.action == "plan":
        cfg = load_config(config_path, args.protocol)
        state = root / (args.protocol + ("-radio" if args.hardware else "-simulation"))
        print(json.dumps(command(args.protocol, cfg, config_path, state, args.hardware), indent=2))
        return 0
    docker_check()
    if args.action == "check":
        print("Local Docker Engine supports the required localhost publication; hardware remains unopened.")
        return 0
    import fcntl
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Global lock shared by all config directories; container-name uniqueness is a second fence.
    with open("/run/lock/quartermaster-mesh-bridge.lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "status":
            item = inspect_container()
            print("Stopped" if item is None else "%s: %s" % (item["Config"]["Image"], item["State"]["Status"]))
        elif args.action == "stop":
            stop()
            print("Bridge stopped; protocol state retained.")
        elif args.action == "build":
            # Build can take minutes. Stream build output; no containers/radios are started.
            for protocol in PORTS:
                subprocess.run(DOCKER + ["build", "--file", str(HERE / ("Dockerfile." + protocol)),
                                        "--tag", "quartermaster-mesh-%s:local" % protocol, str(HERE)], check=True)
        else:
            cfg = load_config(config_path, args.protocol)
            if args.hardware:
                validate_hardware(cfg, args.protocol)
            if args.action == "switch":
                stop()
            elif inspect_container() is not None:
                raise ValueError("An owner already exists; use switch or stop explicitly.")
            if args.hardware:
                check_usb(cfg)
            network()
            state = root / (args.protocol + ("-radio" if args.hardware else "-simulation"))
            state.mkdir(parents=True, exist_ok=True, mode=0o700)
            run(command(args.protocol, cfg, config_path, state, args.hardware))
            mode = ("saved radio preferences (new state starts receive-only)" if args.protocol == "meshtastic"
                    else "TX-enabled bridge" if cfg.get("tx_enabled") else "receive-only bridge") \
                if args.hardware else "NO-RADIO simulation"
            print("Started %s %s at 127.0.0.1:%d; verify logs/health before connecting Desktop." % (
                args.protocol, mode, PORTS[args.protocol]))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print("Bridge stopped: %s" % exc, file=sys.stderr)
        raise SystemExit(1)
