"""Pinned companion API acceptance using loopback and fake radios only."""
import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import meshcore_host as host


class FakeRadio:
    def __init__(self, block=False, fail=False):
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.sent = []
        self.fail = fail
        if not block:
            self.release.set()

    async def send(self, raw):
        self.started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("Synthetic TX failure")
        self.sent.append(bytes(raw))
        return {"airtime_ms": 10}


class StateTests(unittest.TestCase):
    def test_channels_validate_size_identity_and_encoding(self):
        channel = dict(index=2, name="Local", key_hex="11" * 16)
        self.assertEqual(host.channels([channel]), [channel])
        for rows in ([channel, channel], [dict(channel, index=True)], [dict(channel, name="x" * 33)],
                     [dict(channel, key_hex="not a key")], [dict(channel, index=8)]):
            with self.assertRaises(ValueError):
                host.channels(rows)

    def test_corrupt_saved_channels_are_not_replaced_with_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "channels.json"
            path.write_text("not JSON")
            with self.assertRaises(ValueError):
                host.ChannelState(directory)
            self.assertEqual(path.read_text(), "not JSON")


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_transmit_waits_for_actual_completion_and_never_claims_inline_ack(self):
        radio = FakeRadio(block=True)
        transmitter = host.Transmitter(radio, enabled=True)
        packet = SimpleNamespace(write_to=lambda: b"synthetic packet")
        transmitter.start()
        pending = asyncio.create_task(transmitter.inject(packet))
        try:
            await asyncio.wait_for(radio.started.wait(), 1)
            self.assertFalse(pending.done())
            radio.release.set()
            self.assertTrue(await pending)
            self.assertFalse(await transmitter.inject(packet, wait_for_ack=True))
            self.assertEqual(len(radio.sent), 1)
        finally:
            await transmitter.stop()

    async def test_transmit_failure_is_not_success_and_is_never_retried(self):
        radio = FakeRadio(fail=True)
        transmitter = host.Transmitter(radio, enabled=True)
        transmitter.start()
        try:
            self.assertFalse(await transmitter.inject(SimpleNamespace(write_to=lambda: b"synthetic")))
            self.assertFalse(radio.sent)
            self.assertTrue(transmitter.queue.empty())
        finally:
            await transmitter.stop()

    async def test_queue_is_bounded_and_shutdown_resolves_all_waiters(self):
        radio = FakeRadio(block=True)
        transmitter = host.Transmitter(radio, enabled=True)
        transmitter.start()
        packet = SimpleNamespace(write_to=lambda: b"synthetic")
        pending = [asyncio.create_task(transmitter.inject(packet)) for _ in range(host.TX_LIMIT + 3)]
        await asyncio.sleep(0)
        self.assertLessEqual(transmitter.queue.qsize(), host.TX_LIMIT)
        self.assertTrue(any(task.done() and task.result() is False for task in pending))
        await transmitter.stop()
        self.assertEqual(await asyncio.wait_for(asyncio.gather(*pending), 1), [False] * len(pending))
        self.assertFalse(radio.sent)
        self.assertFalse(await transmitter.inject(packet))

    async def test_canceled_queued_message_is_not_transmitted(self):
        radio = FakeRadio(block=True)
        transmitter = host.Transmitter(radio, enabled=True)
        transmitter.start()
        packet = SimpleNamespace(write_to=lambda: b"synthetic")
        first = asyncio.create_task(transmitter.inject(packet))
        await asyncio.wait_for(radio.started.wait(), 1)
        queued = asyncio.create_task(transmitter.inject(packet))
        await asyncio.sleep(0)
        queued.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await queued
        radio.release.set()
        self.assertTrue(await first)
        await asyncio.wait_for(transmitter.queue.join(), 1)
        await transmitter.stop()
        self.assertEqual(len(radio.sent), 1)


@unittest.skipUnless(importlib.util.find_spec("openhop_core"), "optional pinned OpenHop package is not installed")
class CompanionMessagingTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def server(self, directory, *, enabled=False, radio=None, configuration=None, simulate=False):
        radio = radio or FakeRadio()
        transmitter = host.Transmitter(radio, enabled)
        transmitter.start()
        bridge, server = host.make_server(directory, configuration, port=0,
                                          tx_enabled=enabled, injector=transmitter.inject, simulate=simulate)
        await bridge.start()
        await server.start()
        reader, writer = await asyncio.open_connection(*server._server.sockets[0].getsockname()[:2])
        pushes = []

        async def read_frame():
            prefix = await asyncio.wait_for(reader.readexactly(3), 2)
            self.assertEqual(prefix[:1], b">")
            return await asyncio.wait_for(reader.readexactly(int.from_bytes(prefix[1:], "little")), 2)

        async def exchange(payload):
            writer.write(b"<" + len(payload).to_bytes(2, "little") + payload)
            await writer.drain()
            while True:
                response = await read_frame()
                if response[0] < 0x80:
                    return response
                pushes.append(response)

        context = SimpleNamespace(bridge=bridge, server=server, radio=radio, transmitter=transmitter,
                                  exchange=exchange, pushes=pushes, reader=reader, writer=writer, read_frame=read_frame)
        try:
            yield context
        finally:
            writer.close()
            await writer.wait_closed()
            await server.stop()
            await transmitter.stop()
            await bridge.stop()
            await asyncio.sleep(0)

    @staticmethod
    def channel(index=0, name=b"Synthetic", key=b"\x11" * 16):
        from openhop_core.companion import constants as codes
        return bytes([codes.CMD_SET_CHANNEL, index]) + name.ljust(32, b"\0") + key

    @staticmethod
    def message(text=b"Synthetic message"):
        from openhop_core.companion import constants as codes
        return bytes([codes.CMD_SEND_CHANNEL_TXT_MSG, codes.TXT_TYPE_PLAIN, 0]) + struct.pack("<I", 1767000000) + text

    async def test_receive_only_persists_channel_and_identity_but_refuses_transmit(self):
        from openhop_core.companion import constants as codes
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory) as ctx:
                self.assertEqual(await ctx.exchange(self.channel()), bytes([codes.RESP_CODE_OK]))
                self.assertEqual((await ctx.exchange(self.message()))[0], codes.RESP_CODE_ERR)
                self.assertFalse(ctx.radio.sent)
            identity = (Path(directory) / "identity.seed").read_bytes()
            async with self.server(directory) as ctx:
                response = await ctx.exchange(bytes([codes.CMD_GET_CHANNEL, 0]))
                self.assertEqual(response[0], codes.RESP_CODE_CHANNEL_INFO)
                self.assertIn(b"Synthetic", response)
                self.assertEqual(response[-16:], b"\x11" * 16)
            self.assertEqual((Path(directory) / "identity.seed").read_bytes(), identity)

    async def test_channel_storage_failure_is_not_acknowledged_or_applied(self):
        from openhop_core.companion import constants as codes
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory) as ctx:
                with patch.object(host.ChannelState, "save", side_effect=OSError("Synthetic disk failure")):
                    response = await ctx.exchange(self.channel())
                self.assertEqual(response[0], codes.RESP_CODE_ERR)
                self.assertIsNone(ctx.bridge.get_channel(0))

    async def test_initial_channels_persist_and_unset_simulation_radio_fields_can_handshake(self):
        from openhop_core.companion import constants as codes
        configuration = dict(frequency=None, bandwidth=None, spreading_factor=None, coding_rate=None,
                             channels=[dict(index=2, name="Configured", key_hex="22" * 16)])
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory, configuration=configuration) as ctx:
                response = await ctx.exchange(bytes([codes.CMD_APP_START, 3]) + bytes(6))
                self.assertEqual(response[0], codes.RESP_CODE_SELF_INFO)
            async with self.server(directory) as ctx:
                self.assertEqual(ctx.bridge.get_channel(2).name, "Configured")
                self.assertEqual(ctx.bridge.get_channel(2).secret[:16], b"\x22" * 16)

    async def test_companion_reports_the_effective_reviewed_transmit_power(self):
        for enabled, expected in ((False, 0), (True, 7)):
            with tempfile.TemporaryDirectory() as directory:
                async with self.server(directory, enabled=enabled, configuration={"tx_power": 7}) as ctx:
                    self.assertEqual(ctx.bridge.get_self_info().tx_power_dbm, expected)

    async def test_actual_example_config_simulation_handshake_is_marked_no_radio(self):
        from openhop_core.companion import constants as codes
        example = json.loads((Path(host.__file__).parent / "bridge.example.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory, configuration=example["meshcore"], simulate=True) as ctx:
                response = await ctx.exchange(bytes([codes.CMD_APP_START, 3]) + bytes(6))
                self.assertEqual(response[0], codes.RESP_CODE_SELF_INFO)
                self.assertIn(b"Simulation", response)
                response = await ctx.exchange(bytes([codes.CMD_DEVICE_QUERY, 14]))
                self.assertEqual(response[0], codes.RESP_CODE_DEVICE_INFO)
                self.assertIn(b"no radio", response)
                self.assertFalse(ctx.radio.sent)

    async def test_channel_success_is_reported_after_radio_completes_not_when_queued(self):
        from openhop_core.companion import constants as codes
        radio = FakeRadio(block=True)
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory, enabled=True, radio=radio) as ctx:
                self.assertEqual(await ctx.exchange(self.channel()), bytes([codes.RESP_CODE_OK]))
                pending = asyncio.create_task(ctx.exchange(self.message()))
                await asyncio.wait_for(radio.started.wait(), 1)
                self.assertFalse(pending.done())
                radio.release.set()
                self.assertEqual(await pending, bytes([codes.RESP_CODE_OK]))
                self.assertEqual(len(radio.sent), 1)
                self.assertFalse([p for p in ctx.pushes if p[0] == codes.PUSH_CODE_SEND_CONFIRMED])

    async def test_channel_radio_failure_returns_companion_error(self):
        from openhop_core.companion import constants as codes
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory, enabled=True, radio=FakeRadio(fail=True)) as ctx:
                await ctx.exchange(self.channel())
                response = await ctx.exchange(self.message())
                self.assertEqual(response[0], codes.RESP_CODE_ERR)
                self.assertFalse(ctx.radio.sent)

    async def test_remote_cli_and_raw_commands_are_not_exposed_as_text_messaging(self):
        from openhop_core.companion import constants as codes
        with tempfile.TemporaryDirectory() as directory:
            async with self.server(directory, enabled=True) as ctx:
                for payload in (bytes([codes.CMD_SEND_TXT_MSG, codes.TXT_TYPE_CLI_COMMAND]) + bytes(20),
                                bytes([codes.CMD_EXPORT_PRIVATE_KEY]), bytes([codes.CMD_SEND_RAW_DATA])):
                    self.assertEqual(await ctx.exchange(payload),
                                     bytes([codes.RESP_CODE_ERR, codes.ERR_CODE_UNSUPPORTED_CMD]))
                self.assertFalse(ctx.radio.sent)

    async def test_direct_message_is_sent_before_any_real_peer_confirmation(self):
        from openhop_core import LocalIdentity
        from openhop_core.companion import CompanionBridge, constants as codes
        from openhop_core.companion.models import Contact
        from openhop_core.protocol import Packet
        replies = []

        async def capture(packet, **kwargs):
            replies.append(packet.write_to())
            return True

        peer = CompanionBridge(LocalIdentity(seed=b"\x66" * 32), capture, node_name="Synthetic peer")
        await peer.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                async with self.server(directory, enabled=True) as ctx:
                    ctx.bridge.add_update_contact(Contact(peer.get_public_key(), name="Peer", adv_type=1, out_path_len=0))
                    peer.add_update_contact(Contact(ctx.bridge.get_public_key(), name="Desktop", adv_type=1, out_path_len=0))
                    payload = bytes([codes.CMD_SEND_TXT_MSG, codes.TXT_TYPE_PLAIN, 0]) + struct.pack("<I", int(time.time())) \
                        + peer.get_public_key()[:6] + b"Synthetic direct"
                    response = await ctx.exchange(payload)
                    self.assertEqual(response[0], codes.RESP_CODE_SENT)
                    self.assertFalse([p for p in ctx.pushes if p[0] == codes.PUSH_CODE_SEND_CONFIRMED])
                    packet = Packet()
                    self.assertTrue(packet.read_from(ctx.radio.sent[0]))
                    await peer.process_received_packet(packet)
                    for _ in range(100):
                        if replies:
                            break
                        await asyncio.sleep(.01)
                    self.assertTrue(replies, "The synthetic peer did not produce a protocol reply")
                    for raw in replies:
                        confirmation = Packet()
                        self.assertTrue(confirmation.read_from(raw))
                        await ctx.bridge.process_received_packet(confirmation)
                    # Only the peer-produced library ACK can cause this push.
                    push = await ctx.read_frame()
                    self.assertEqual(push[0], codes.PUSH_CODE_SEND_CONFIRMED)
        finally:
            await peer.stop()

    async def test_actual_upstream_received_channel_message_is_synced_once(self):
        from openhop_core import LocalIdentity
        from openhop_core.companion import CompanionBridge, constants as codes
        from openhop_core.protocol import Packet
        outgoing = []

        async def capture(packet, **kwargs):
            outgoing.append(packet.write_to())
            return True

        remote = CompanionBridge(LocalIdentity(seed=b"\x55" * 32), capture, node_name="Synthetic peer")
        remote.set_channel(0, "Synthetic", b"\x11" * 16)
        await remote.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                async with self.server(directory) as ctx:
                    await ctx.exchange(self.channel())
                    self.assertTrue(await remote.send_channel_message(0, "Synthetic inbound"))
                    packet = Packet()
                    self.assertTrue(packet.read_from(outgoing[0]))
                    packet._rssi, packet._snr = -61, 20
                    await ctx.bridge.process_received_packet(packet)
                    response = await ctx.exchange(bytes([codes.CMD_SYNC_NEXT_MESSAGE]))
                    self.assertIn(b"Synthetic inbound", response)
                    second = await ctx.exchange(bytes([codes.CMD_SYNC_NEXT_MESSAGE]))
                    self.assertNotIn(b"Synthetic inbound", second)
                    self.assertFalse(ctx.radio.sent)
        finally:
            await remote.stop()

    async def test_simulation_rejects_tx_true_before_constructing_radio(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(host, "make_radio", side_effect=AssertionError("Opened USB")):
                with self.assertRaisesRegex(ValueError, "Simulation"):
                    await host.serve({"tx_enabled": True}, directory, simulate=True)

    async def test_server_stop_failure_still_closes_radio_spi_and_gpio(self):
        closed = []

        async def nothing():
            pass

        async def fail():
            raise RuntimeError("Synthetic server cleanup failure")

        bridge = SimpleNamespace(start=nothing, stop=nothing)
        server = SimpleNamespace(start=nothing, stop=fail)
        radio = SimpleNamespace(begin=lambda: True, set_rx_callback=lambda callback: None,
                                cleanup=lambda: closed.append("radio"))
        spi = SimpleNamespace(close=lambda: closed.append("spi"))
        gpio = SimpleNamespace(cleanup_all=lambda: closed.append("gpio"))
        stop = asyncio.Event()
        stop.set()
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(host, "make_server", return_value=(bridge, server)), \
                    patch.object(host, "make_radio", return_value=(radio, spi, gpio)):
                with self.assertRaisesRegex(RuntimeError, "cleanup failure"):
                    await host.serve(dict(tx_enabled=False, hardware_reviewed=True, region="US"),
                                     directory, simulate=False, stop_event=stop)
        self.assertEqual(closed, ["radio", "spi", "gpio"])


if __name__ == "__main__":
    unittest.main()
