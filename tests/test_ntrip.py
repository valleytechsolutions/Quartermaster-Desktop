import socket
import threading
import time

import pytest

from qmdesk import ntrip, rtkconfig
from qmdesk.rtkgps import command

SETTINGS = dict(rtkconfig.DEFAULTS, host="localhost", mountpoint="RTCM", enabled=True, tls=False)
GGA = command("GNGGA,123519,4807.038,N,01131.000,E,1,20,0.9,545.4,M,46.9,M,,")


def rtcm(payload=b"\x3e\xd0\x00\x00"):
    body = b"\xd3" + len(payload).to_bytes(2, "big") + payload
    return body + ntrip.crc24q(body).to_bytes(3, "big")


def test_rtcm_checksum_reference_and_split_frames():
    assert ntrip.crc24q(b"123456789") == 0xcde703
    decoder = ntrip.RTCM()
    frame = rtcm()
    corrupt = frame[:-1] + bytes([frame[-1] ^ 1])
    assert decoder.feed(b"garbage" + corrupt + frame[:4]) == []
    assert decoder.feed(frame[4:] + frame) == [frame, frame]
    for _ in range(100):
        decoder.feed(b"\xd3\xff" * 2048)
        assert len(decoder.buffer) < 1029


def test_chunked_split_extensions_and_end_preserve_final_data():
    decoder = ntrip.Chunked()
    assert decoder.feed(b"3;name=value\r\nA") == b""
    assert decoder.feed(b"BC\r\n2\r\nDE\r\n0\r\n\r\n") == b"ABCDE"
    assert decoder.ended and not decoder.buffer
    for invalid in (b"xyz\r\n", b"10001\r\n", b"1\r\nX!!", b"x" * 129):
        with pytest.raises(ValueError):
            ntrip.Chunked().feed(invalid)


class Socket:
    def __init__(self, *parts):
        self.parts, self.sent = list(parts), []

    def recv(self, size):
        return self.parts.pop(0) if self.parts else b""

    def sendall(self, data):
        self.sent.append(data)


@pytest.mark.parametrize("head,chunked", [(b"ICY 200 OK\r\n", False),
    (b"HTTP/1.1 200 OK\r\nContent-Type: gnss/data\r\n\r\n", False),
    (b"HTTP/1.1 200 OK\r\nTransfer-Encoding:chunked\r\n\r\n", True)])
def test_supported_caster_handshakes(head, chunked):
    sock = Socket(head[:8], head[8:] + rtcm())
    body, framing = ntrip.handshake(sock, SETTINGS, GGA)
    assert body == rtcm() and framing is chunked
    assert b"Ntrip-GGA:" in sock.sent[0]


@pytest.mark.parametrize("response", [b"HTTP/1.1 401 Unauthorized\r\n\r\nsecret server body",
    b"SOURCETABLE 200 OK\r\n", b"HTTP/1.1 200 OK\r\nContent-Type: gnss/sourcetable\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Encoding:gzip\r\n\r\n", b"X" * 16385])
def test_refused_or_wrong_caster_data_is_not_forwarded(response):
    with pytest.raises((ConnectionError, ValueError)) as exc:
        ntrip.handshake(Socket(response), SETTINGS, None)
    assert "secret server body" not in str(exc.value)


def test_position_sending_is_optional_and_ipv6_host_is_formatted():
    request = ntrip.request(dict(SETTINGS, host="::1", username="user", password="pass", send_gga=False), GGA)
    assert b"Host: [::1]:2101" in request
    assert b"Authorization: Basic dXNlcjpwYXNz" in request
    assert b"GNGGA" not in request


@pytest.mark.parametrize("chunked,send_gga", [(False, False), (True, True)])
def test_local_caster_delivery_and_prompt_shutdown(chunked, send_gga):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)
    stop = threading.Event()
    requests, errors = [], []
    frame = rtcm()

    def caster():
        try:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(0.2)
                data = b""
                while b"\r\n\r\n" not in data:
                    data += conn.recv(4096)
                requests.append(data)
                header = b"HTTP/1.1 200 OK\r\n" + (b"Transfer-Encoding:chunked\r\n" if chunked else b"") + b"\r\n"
                payload = b"noise" + frame
                if chunked:
                    payload = ("%x\r\n" % len(payload)).encode() + payload + b"\r\n"
                conn.sendall(header + payload)
                while not stop.is_set():
                    try:
                        data = conn.recv(4096)
                        if not data:
                            break
                        requests.append(data)
                    except socket.timeout:
                        continue
        except OSError as exc:
            errors.append(exc)
        finally:
            listener.close()

    server = threading.Thread(target=caster, daemon=True)
    server.start()
    client = ntrip.Client(dict(SETTINGS, host="127.0.0.1", port=listener.getsockname()[1], send_gga=send_gga), lambda: GGA)
    client.start()
    try:
        deadline = time.monotonic() + 4
        while not client.snapshot()["bytes"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert client.take() == [frame]
        assert client.snapshot()["state"] == "receiving"
        assert (b"GNGGA" in b"".join(requests)) is send_gga
        started = time.monotonic()
        client.stop()
        assert time.monotonic() - started < 2
        assert not client.worker.is_alive() and client.take() == []
    finally:
        client.stop()
        stop.set()
        server.join(2)
        listener.close()
    assert not server.is_alive() and not errors


def test_queue_is_bounded_and_old_corrections_are_dropped():
    client = ntrip.Client(SETTINGS, lambda: None)
    for _ in range(100):
        client.frames.append((time.monotonic() - 6, rtcm()))
    assert len(client.frames) == 64
    assert client.take() == [] and client.snapshot()["dropped_frames"] == 64
    for _ in range(20):
        client.frames.append((time.monotonic(), rtcm()))
    assert len(client.take()) == 8


class ManagedSocket(Socket):
    def __init__(self, *parts):
        super().__init__(*parts)
        self.closed = False

    def settimeout(self, timeout):
        pass

    def shutdown(self, how):
        self.closed = True

    def close(self):
        self.closed = True


def test_stalled_dns_cancel_returns_without_waiting_and_never_sends_after_release():
    entered, release = threading.Event(), threading.Event()
    sock, calls, gga_calls = ManagedSocket(), [], []

    def unresolved(address, timeout):
        calls.append(address)
        entered.set()
        assert release.wait(3)
        return sock

    client = ntrip.Client(SETTINGS, lambda: gga_calls.append(True) or GGA, connector=unresolved)
    client.start()
    try:
        assert entered.wait(1)
        client.start()  # starting the same connection twice cannot create another resolver worker
        client.frames.append((time.monotonic(), rtcm()))
        started = time.monotonic()
        client.cancel()
        assert time.monotonic() - started < 0.5
        assert client.is_alive() and client.take() == []
        assert len(calls) == 1 and client.snapshot()["state"] == "stopping"
    finally:
        release.set()
        client.stop(timeout=1)
    assert not client.is_alive() and sock.closed
    assert not sock.sent and not gga_calls
    assert client.snapshot()["state"] == "stopped"


def test_default_connector_can_be_cancelled_while_system_resolver_is_blocked(monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def unresolved(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        raise socket.gaierror("resolver unavailable")

    monkeypatch.setattr(ntrip.socket, "getaddrinfo", unresolved)
    client = ntrip.Client(SETTINGS, lambda: GGA)
    client.start()
    try:
        assert entered.wait(1)
        began = time.monotonic()
        client.cancel()
        assert time.monotonic() - began < 0.5 and client.is_alive()
    finally:
        release.set()
        client.stop(timeout=1)
    assert not client.is_alive() and client.take() == []


def test_cancel_can_close_socket_during_tls_handshake(monkeypatch):
    entered, released = threading.Event(), threading.Event()
    raw = ManagedSocket()

    class Wrapped(ManagedSocket):
        def do_handshake(self):
            entered.set()
            assert released.wait(3)
            raise OSError("closed during handshake")

        def shutdown(self, how):
            super().shutdown(how)
            released.set()

    wrapped = Wrapped()

    class Context:
        def wrap_socket(self, sock, *, server_hostname, do_handshake_on_connect):
            assert sock is raw and not do_handshake_on_connect
            return wrapped

    monkeypatch.setattr(ntrip.ssl, "create_default_context", Context)
    client = ntrip.Client(dict(SETTINGS, tls=True), lambda: GGA, connector=lambda *a, **k: raw)
    client.start()
    try:
        assert entered.wait(1)
        client.cancel()
        assert released.wait(0.5)
    finally:
        released.set()
        client.stop(timeout=1)
    assert not client.is_alive() and wrapped.closed and not wrapped.sent


def test_frame_age_starts_when_receive_completes(monkeypatch):
    clock, observed = [100.0], {}
    frame = rtcm()
    monkeypatch.setattr(ntrip.time, "monotonic", lambda: clock[0])

    class Delayed(ManagedSocket):
        def recv(self, size):
            data = super().recv(size)
            if data == frame:
                clock[0] += 2
            return data

    sock = Delayed(b"HTTP/1.1 200 OK\r\n\r\n", frame)
    client = ntrip.Client(dict(SETTINGS, send_gga=False), lambda: None, connector=lambda *a, **k: sock)
    original = client.status

    def status(state, reason):
        original(state, reason)
        if state == "receiving":
            observed["age"] = client.snapshot()["age_seconds"]
            clock[0] += 4
            observed["frames"] = client.take()
            client.halt.set()

    monkeypatch.setattr(client, "status", status)
    client.session()
    assert observed == {"age": 0, "frames": [frame]}
    assert sock.closed


def test_cancelled_receive_cannot_refill_the_queue():
    class Cancelled(ManagedSocket):
        def recv(self, size):
            data = super().recv(size)
            if data == frame:
                client.cancel()
            return data

    frame = rtcm()
    sock = Cancelled(b"HTTP/1.1 200 OK\r\n\r\n", frame)
    client = ntrip.Client(dict(SETTINGS, send_gga=False), lambda: None, connector=lambda *a, **k: sock)
    client.session()
    assert not client.frames and client.received == 0 and sock.closed


@pytest.mark.parametrize("error", [ConnectionError, ValueError])
def test_external_exception_text_is_never_shown_as_caster_status(monkeypatch, error):
    def connector(*args, **kwargs):
        raise error("private-account-sentinel")

    client = ntrip.Client(SETTINGS, lambda: None, connector=connector)
    messages = []
    original = client.status

    def status(state, reason):
        messages.append(reason)
        original(state, reason)
        if state == "error":
            client.halt.set()

    monkeypatch.setattr(client, "status", status)
    client.run()
    assert "Correction connection unavailable" in messages
    assert "private-account-sentinel" not in " ".join(messages)
