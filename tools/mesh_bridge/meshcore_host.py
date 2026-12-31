"""MeshStick companion using pinned openHop APIs and explicit local TX opt-in.

Receive-only is the default. No forwarding or advertisement loop is started.
The identity and user-selected channels persist privately.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path
import signal

MAX_CHANNELS = 8
RX_LIMIT = 256
TX_LIMIT = 16
TX_TIMEOUT = 30
RADIO_FIELDS = ("frequency", "bandwidth", "spreading_factor", "coding_rate", "preamble_length")


def channels(value):
    """Validate configuration; key material is handled by the upstream library."""
    if not isinstance(value, list) or len(value) > MAX_CHANNELS:
        raise ValueError("MeshCore channels must be a list of at most eight entries")
    result, indices = [], set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Invalid MeshCore channel entry")
        index, name, key = item.get("index"), item.get("name"), item.get("key_hex")
        if type(index) is not int or not 0 <= index < MAX_CHANNELS or index in indices:
            raise ValueError("MeshCore channel indexes must be unique integers from zero to seven")
        if not isinstance(name, str) or not name or len(name.encode("utf-8")) > 32 or "\x00" in name:
            raise ValueError("MeshCore channel names must contain one to 32 UTF-8 bytes")
        if not isinstance(key, str) or len(key) not in (32, 64):
            raise ValueError("MeshCore channel key_hex must contain 32 or 64 hexadecimal characters")
        try:
            secret = bytes.fromhex(key)
        except ValueError:
            raise ValueError("Invalid MeshCore channel key encoding") from None
        if len(secret) not in (16, 32):
            raise ValueError("Invalid MeshCore channel key length")
        indices.add(index)
        result.append(dict(index=index, name=name, key_hex=secret.hex()))
    return sorted(result, key=lambda row: row["index"])


class ChannelState:
    def __init__(self, state, initial=()):
        self.path = Path(state) / "channels.json"
        self.rows = channels(list(initial))
        if self.path.exists():
            with self.path.open("rb") as source:
                raw = source.read(16385)
            if len(raw) > 16384:
                raise ValueError("MeshCore channel state exceeds its size limit")
            saved = json.loads(raw)
            if not isinstance(saved, dict) or saved.get("version") != 1:
                raise ValueError("Unsupported MeshCore channel state")
            self.rows = channels(saved.get("channels"))

    def save(self, rows):
        rows = channels(rows)
        temporary = self.path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as out:
                json.dump({"version": 1, "channels": rows}, out, ensure_ascii=True)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self.path)
            os.chmod(self.path, 0o600)
        finally:
            temporary.unlink(missing_ok=True)
        self.rows = rows


class Transmitter:
    """One bounded sender; success means TX completed, never a peer ACK."""
    def __init__(self, radio, enabled=False):
        self.radio, self.enabled = radio, enabled
        self.queue = asyncio.Queue(maxsize=TX_LIMIT)
        self.task = None
        self.closed = False

    def start(self):
        if self.enabled:
            self.task = asyncio.create_task(self._run())

    async def inject(self, packet, wait_for_ack=False, expected_crc=None):
        # CompanionFrameServer tracks later ACKs itself. An inline ACK caller
        # must not mistake this radio's TX completion for remote reception.
        if not self.enabled or self.closed or wait_for_ack:
            return False
        try:
            raw = bytes(packet.write_to())
        except (TypeError, ValueError):
            return False
        if not raw or len(raw) > 255:
            return False
        done = asyncio.get_running_loop().create_future()
        try:
            self.queue.put_nowait((raw, done))
        except asyncio.QueueFull:
            return False
        return await done

    async def _run(self):
        while True:
            raw, done = await self.queue.get()
            try:
                if done.cancelled():
                    continue
                metadata = await asyncio.wait_for(self.radio.send(raw), TX_TIMEOUT)
                if not done.done():
                    done.set_result(isinstance(metadata, dict))
            except asyncio.CancelledError:
                if not done.done():
                    done.set_result(False)
                raise
            except Exception:
                logging.warning("MeshCore transmission did not complete; delivery is not confirmed")
                if not done.done():
                    done.set_result(False)
            finally:
                self.queue.task_done()

    async def stop(self):
        self.closed = True
        while not self.queue.empty():
            _, done = self.queue.get_nowait()
            if not done.done():
                done.set_result(False)
            self.queue.task_done()
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task


async def deny_transmit(*args, **kwargs):
    return False


def identity_seed(path):
    path = Path(path)
    try:
        with path.open("xb") as stream:
            os.chmod(path, 0o600)
            stream.write(os.urandom(32))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        pass
    with path.open("rb") as source:
        seed = source.read(33)
    if len(seed) != 32:
        raise ValueError("Invalid identity file; restore the saved identity, do not silently replace it.")
    return seed


def make_server(state, radio_config=None, *, bind="127.0.0.1", port=5000, tx_enabled=False, injector=None, simulate=False):
    from openhop_core import LocalIdentity
    from openhop_core.companion import CompanionBridge, CompanionFrameServer
    from openhop_core.companion import constants as codes

    state = Path(state)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    radio_config = radio_config or {}
    saved = ChannelState(state, radio_config.get("channels", []))
    if saved.rows and not saved.path.exists():
        saved.save(saved.rows)
    reported_radio = {key: radio_config[key] for key in RADIO_FIELDS if radio_config.get(key) is not None}
    reported_radio["tx_power"] = radio_config.get("tx_power", 0) if tx_enabled else 0
    identity = LocalIdentity(seed=identity_seed(state / "identity.seed"))
    bridge = CompanionBridge(identity, injector if tx_enabled and injector else deny_transmit,
                             node_name="Quartermaster Simulation" if simulate else
                             "Quartermaster" if tx_enabled else "Quartermaster Receive Only",
                             max_contacts=256, max_channels=8, offline_queue_size=128,
                             radio_config=reported_radio)
    for channel in saved.rows:
        bridge.set_channel(channel["index"], channel["name"], bytes.fromhex(channel["key_hex"]))

    class PersistentServer(CompanionFrameServer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.channel_lock = asyncio.Lock()

        async def _cmd_set_channel(self, data):
            # Persist standard companion channel configuration before reporting
            # success or changing the active receive configuration.
            async with self.channel_lock:
                if len(data) not in (49, 65, 97) or data[0] >= MAX_CHANNELS:
                    self._write_err(codes.ERR_CODE_ILLEGAL_ARG)
                    return
                try:
                    name = data[1:33].split(b"\x00", 1)[0].decode("utf-8").strip()
                    key = bytes.fromhex(data[33:].decode("ascii")) if len(data) == 97 else data[33:]
                    rows = [row for row in saved.rows if row["index"] != data[0]]
                    remove = not name and not any(key)
                    if not remove:
                        rows.append(dict(index=data[0], name=name, key_hex=key.hex()))
                    rows = channels(rows)
                    writing = asyncio.create_task(asyncio.to_thread(saved.save, rows))
                    try:
                        await asyncio.shield(writing)
                    except asyncio.CancelledError:
                        # Finish the atomic write before the old client task is
                        # released, preventing a late save after shutdown.
                        await writing
                        raise
                except (ValueError, UnicodeError, OSError):
                    self._write_err(codes.ERR_CODE_ILLEGAL_ARG)
                    return
                if remove:
                    bridge.remove_channel(data[0])
                else:
                    bridge.set_channel(data[0], name, key)
                self._write_ok()

        async def _cmd_send_txt_msg(self, data):
            if not data or data[0] != codes.TXT_TYPE_PLAIN:
                self._write_err(codes.ERR_CODE_UNSUPPORTED_CMD)
                return
            await super()._cmd_send_txt_msg(data)

        async def _cmd_send_channel_txt_msg(self, data):
            if not data or data[0] != codes.TXT_TYPE_PLAIN:
                self._write_err(codes.ERR_CODE_UNSUPPORTED_CMD)
                return
            await super()._cmd_send_channel_txt_msg(data)

    server = PersistentServer(bridge, identity.get_public_key()[:1].hex(),
                              bind_address=bind, port=port, device_model="Quartermaster Simulation (no radio)" if simulate
                              else "Quartermaster MeshStick",
                              heartbeat_interval=15, client_idle_timeout_sec=600)
    # No identity export, signing service, arbitrary raw send, or radio retune.
    # Unrecognized/disabled commands use the upstream unsupported-command reply.
    allowed = ("CMD_APP_START", "CMD_DEVICE_QUERY", "CMD_GET_CONTACTS", "CMD_GET_CONTACT_BY_KEY",
               "CMD_GET_CHANNEL", "CMD_SYNC_NEXT_MESSAGE", "CMD_GET_BATT_AND_STORAGE", "CMD_GET_STATS",
               "CMD_GET_ADVERT_PATH", "CMD_GET_DEVICE_TIME", "CMD_GET_TUNING_PARAMS",
               "CMD_GET_AUTOADD_CONFIG", "CMD_GET_DEFAULT_FLOOD_SCOPE", "CMD_GET_ALLOWED_REPEAT_FREQ", "CMD_SET_CHANNEL")
    if tx_enabled:
        allowed += ("CMD_SEND_TXT_MSG", "CMD_SEND_CHANNEL_TXT_MSG", "CMD_SEND_SELF_ADVERT",
                    "CMD_ADD_UPDATE_CONTACT", "CMD_REMOVE_CONTACT")
    allowed_codes = {getattr(codes, name) for name in allowed}
    server._cmd_handlers = {key: value for key, value in server._cmd_handlers.items() if key in allowed_codes}
    return bridge, server


def make_radio(config):
    # Imported only after an explicit hardware start. Simulation never imports USB/SPI libraries.
    from openhop_core.hardware.ch341.ch341_gpio_manager import CH341GPIOManager
    from openhop_core.hardware.lora.LoRaRF.SX126x import set_gpio_manager, set_spi_transport
    from openhop_core.hardware.sx1262_wrapper import SX1262Radio
    from openhop_core.hardware.transports.ch341_spi_transport import CH341SPITransport

    bus, address = [int(part) for part in config["usb_device"].split("/")[-2:]]
    select = dict(vid=0x1A86, pid=0x5512, bus=bus, address=address,
                  serial_number=config.get("usb_serial") or None)
    gpio = CH341GPIOManager(**select)
    spi = None
    try:
        spi = CH341SPITransport(**select, auto_setup_gpio=False)
        set_gpio_manager(gpio)
        set_spi_transport(spi)
        options = {key: config["meshcore"][key] for key in RADIO_FIELDS if key in config["meshcore"]}
        power = config["meshcore"].get("tx_power", 0) if config.get("tx_enabled") else 0
        radio = SX1262Radio(bus_id=0, cs_id=0, cs_pin=0, reset_pin=2, busy_pin=4, irq_pin=6,
                            txen_pin=-1, rxen_pin=1, use_dio2_rf=True, use_dio3_tcxo=True,
                            dio3_tcxo_voltage=1.8, tx_power=power, **options)
        return radio, spi, gpio
    except BaseException:
        try:
            if spi:
                spi.close()
        finally:
            gpio.cleanup_all()
        raise


async def serve(config, state, *, simulate=True, bind="127.0.0.1", port=5000, stop_event=None):
    from openhop_core.protocol import Packet

    enabled = config.get("tx_enabled")
    if type(enabled) is not bool or (simulate and enabled):
        raise ValueError("Simulation requires tx_enabled=false; physical TX requires explicit opt-in.")
    if not simulate and (config.get("hardware_reviewed") is not True or config.get("region", "UNSET") == "UNSET"):
        raise ValueError("Review hardware and select region before opening USB.")
    if enabled and (type(config.get("meshcore", {}).get("tx_power")) is not int or
                    not 0 <= config["meshcore"]["tx_power"] <= 22):
        raise ValueError("Explicit MeshCore TX requires reviewed tx_power from zero to 22 dBm")
    transmitter = Transmitter(None, enabled)
    bridge, server = make_server(state, config.get("meshcore"), bind=bind, port=port,
                                 tx_enabled=enabled, injector=transmitter.inject, simulate=simulate)
    queue = asyncio.Queue(maxsize=RX_LIMIT)
    radio = spi = gpio = None
    consumer = None

    async def consume():
        while True:
            data, rssi, snr = await queue.get()
            packet = Packet()
            try:
                if not packet.read_from(data):
                    continue
                packet._rssi = rssi
                packet._snr = max(-128, min(127, round(snr * 4)))
                await bridge.process_received_packet(packet)
                # Raw RX push once; never feed both a dispatcher and bridge.
                server.push_rx_raw(snr, rssi, data)
            except (ValueError, TypeError, IndexError):
                logging.warning("Discarded malformed received packet")

    def received(data):
        if len(data) > 255:
            return
        try:
            queue.put_nowait((bytes(data), radio.get_last_rssi(), radio.get_last_snr()))
        except asyncio.QueueFull:
            pass

    stop_event = stop_event or asyncio.Event()
    try:
        await bridge.start()
        if not simulate:
            radio, spi, gpio = make_radio(config)
            if radio.begin() is False:
                raise RuntimeError("MeshStick radio initialization failed.")
            transmitter.radio = radio
            transmitter.start()
            consumer = asyncio.create_task(consume())
            consumer.add_done_callback(lambda task: stop_event.set() if not task.cancelled() and task.exception() else None)
            radio.set_rx_callback(received)
        await server.start()
        logging.warning("MeshCore companion ready; %s", "NO RADIO" if simulate else
                        "explicit TX enabled" if enabled else "receive only")
        await stop_event.wait()
        if consumer and consumer.done() and not consumer.cancelled() and consumer.exception():
            raise RuntimeError("MeshCore receive processing stopped") from consumer.exception()
    finally:
        failures = []
        for stop in (server.stop, transmitter.stop, bridge.stop):
            try:
                await stop()
            except BaseException as exc:
                failures.append(exc)
        if consumer:
            consumer.cancel()
            try:
                await consumer
            except asyncio.CancelledError:
                pass
            except BaseException as exc:
                failures.append(exc)
        for resource, method in ((radio, "cleanup"), (spi, "close"), (gpio, "cleanup_all")):
            try:
                if resource:
                    getattr(resource, method)()
            except BaseException as exc:
                failures.append(exc)
        if failures:
            raise failures[0]


async def main_async(args):
    cfg = json.loads(args.config.read_text())
    args.state.mkdir(parents=True, exist_ok=True, mode=0o700)
    stopped = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stopped.set)
    # Container-only wildcard: the controller publishes ONLY host127.0.0.1 and
    # uses a dedicated bridge. Direct/test callers default to loopback.
    await serve(cfg, args.state, simulate=args.simulate, bind="0.0.0.0", stop_event=stopped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--simulate", action="store_true")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    asyncio.run(main_async(parser.parse_args()))
