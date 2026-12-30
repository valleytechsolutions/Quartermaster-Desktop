"""Bounded NTRIP correction transport. Only complete, checksum-valid RTCM3 reaches the receiver."""
import base64
from collections import deque
import socket
import ssl
import threading
import time
from urllib.parse import quote

from . import __version__, rtkconfig


class StreamError(ValueError):
    """An application-authored error safe to show without connection or account details."""


def crc24q(data):
    """RTCM's transmission-error checksum (not an authentication mechanism)."""
    crc = 0
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc & 0xffffff


class RTCM:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        frames = []
        while self.buffer:
            start = self.buffer.find(b"\xd3")
            if start < 0:
                self.buffer.clear()
                break
            del self.buffer[:start]
            if len(self.buffer) < 3:
                break
            if self.buffer[1] & 0xfc:
                del self.buffer[0]
                continue
            length = ((self.buffer[1] & 3) << 8) | self.buffer[2]
            size = length + 6
            if len(self.buffer) < size:
                break
            frame = bytes(self.buffer[:size])
            if length >= 2 and crc24q(frame[:-3]) == int.from_bytes(frame[-3:], "big"):
                frames.append(frame)
                del self.buffer[:size]
            else:
                del self.buffer[0]
        return frames


class Chunked:
    def __init__(self):
        self.buffer, self.remaining = bytearray(), None
        self.ended = False

    def feed(self, data):
        if self.ended:
            return b""
        self.buffer.extend(data)
        output = bytearray()
        while True:
            if self.remaining is None:
                end = self.buffer.find(b"\r\n")
                if end < 0:
                    if len(self.buffer) > 128:
                        raise StreamError("Invalid correction stream framing")
                    break
                try:
                    self.remaining = int(self.buffer[:end].split(b";", 1)[0], 16)
                except ValueError:
                    raise StreamError("Invalid correction stream framing") from None
                del self.buffer[:end + 2]
                if self.remaining == 0:
                    self.ended = True
                    self.buffer.clear()
                    break
                if not 0 < self.remaining <= 65536:
                    raise StreamError("Correction stream chunk is too large")
            if len(self.buffer) < self.remaining + 2:
                break
            if self.buffer[self.remaining:self.remaining + 2] != b"\r\n":
                raise StreamError("Invalid correction stream framing")
            output.extend(self.buffer[:self.remaining])
            del self.buffer[:self.remaining + 2]
            self.remaining = None
        return bytes(output)


def request(settings, gga=None):
    host = settings["host"]
    if ":" in host and not host.startswith("["):
        host = "[" + host + "]"
    lines = ["GET /%s HTTP/1.1" % quote(settings["mountpoint"], safe=""),
             "Host: %s:%d" % (host, settings["port"]), "Ntrip-Version: Ntrip/2.0",
             "User-Agent: NTRIP Quartermaster-Desktop/%s" % __version__, "Accept: */*", "Connection: close"]
    if settings["username"] or settings["password"]:
        pair = (settings["username"] + ":" + settings["password"]).encode("utf-8")
        lines.append("Authorization: Basic " + base64.b64encode(pair).decode("ascii"))
    if settings["send_gga"] and gga:
        lines.append("Ntrip-GGA: " + gga.decode("ascii").strip())
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def handshake(sock, settings, gga):
    sock.sendall(request(settings, gga))
    data = b""
    while b"\r\n" not in data:
        part = sock.recv(4096)
        if not part:
            raise StreamError("Caster closed the connection")
        data += part
        if len(data) > 16384:
            raise StreamError("Caster response headers are too large")
    first, rest = data.split(b"\r\n", 1)
    fields = first.split()
    if len(fields) < 2 or fields[1] != b"200" or not (first.startswith(b"HTTP/") or first.startswith(b"ICY ")):
        code = fields[1].decode("ascii", errors="ignore") if len(fields) > 1 and len(fields[1]) == 3 and fields[1].isdigit() else "unknown"
        raise StreamError("Caster refused the stream (status %s); check account and mountpoint" % code)
    if first.startswith(b"ICY "):
        return rest, False  # legacy NTRIP may start RTCM immediately after this line
    while b"\r\n\r\n" not in data:
        part = sock.recv(4096)
        if not part:
            raise StreamError("Caster headers ended early")
        data += part
        if len(data) > 16384:
            raise StreamError("Caster response headers are too large")
    headers, body = data.split(b"\r\n\r\n", 1)
    values = {}
    for line in headers.lower().split(b"\r\n")[1:]:
        key, separator, value = line.partition(b":")
        if separator:
            values[key.strip()] = value.strip()
    if b"sourcetable" in values.get(b"content-type", b""):
        raise StreamError("Caster returned its source table; choose a correction mountpoint")
    if values.get(b"content-encoding", b"identity") != b"identity":
        raise StreamError("Compressed correction streams are not supported")
    transfer = values.get(b"transfer-encoding", b"identity")
    if transfer not in (b"identity", b"chunked"):
        raise StreamError("Unsupported correction stream framing")
    return body, transfer == b"chunked"


class Client:
    def __init__(self, settings, gga, connector=socket.create_connection):
        self.settings, self.gga, self.connector = rtkconfig.validated(settings), gga, connector
        self.halt, self.lock = threading.Event(), threading.Lock()
        self.frames = deque(maxlen=64)
        self.sock = None
        self.worker = None
        self.state, self.reason = "connecting", "Connecting to correction service"
        self.received, self.last_received, self.dropped = 0, None, 0

    def start(self):
        with self.lock:
            if self.worker is None and not self.halt.is_set():
                self.worker = threading.Thread(target=self.run, name="ntrip", daemon=True)
                self.worker.start()

    def is_alive(self):
        return self.worker is not None and self.worker.is_alive()

    def snapshot(self):
        with self.lock:
            return {"state": self.state, "message": self.reason, "bytes": self.received,
                    "age_seconds": None if self.last_received is None else time.monotonic() - self.last_received,
                    "dropped_frames": self.dropped}

    def status(self, state, reason):
        with self.lock:
            if not self.halt.is_set() or state == "stopped":
                self.state, self.reason = state, reason

    def take(self):
        now = time.monotonic()
        with self.lock:
            if self.halt.is_set():
                return []
            result = []
            while self.frames and len(result) < 8:
                stamp, frame = self.frames.popleft()
                if now - stamp <= 5:
                    result.append(frame)
                else:
                    self.dropped += 1
            return result

    def cancel(self):
        """Cancel without waiting for DNS, connect or TLS; the owner retains us until is_alive() is false."""
        self.halt.set()
        with self.lock:
            sock = self.sock
            self.frames.clear()
            if self.state != "stopped":
                self.state, self.reason = "stopping", "Closing correction connection"
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def stop(self, timeout=5):
        """Cancel and optionally wait. Serial readers use cancel() and never join a network worker."""
        self.cancel()
        if self.worker is not None and self.worker is not threading.current_thread():
            self.worker.join(timeout)

    def run(self):
        while not self.halt.is_set():
            try:
                self.status("connecting", "Connecting to correction service")
                self.session()
            except ssl.SSLError:
                self.status("error", "TLS verification failed; check the caster address and certificate")
            except (OSError, ValueError) as exc:
                # Server bodies, request headers, credentials and locations are never logged.
                message = str(exc) if isinstance(exc, StreamError) else "Correction connection unavailable"
                self.status("error", message[:160])
            finally:
                with self.lock:
                    sock, self.sock = self.sock, None
                    self.frames.clear()
                if sock is not None:
                    sock.close()
            self.halt.wait(5)
        self.status("stopped", "Corrections stopped")

    def session(self):
        settings = self.settings
        sock = self.connector((settings["host"].strip("[]"), settings["port"]), timeout=4)
        try:
            with self.lock:
                if self.halt.is_set():
                    return
                self.sock = sock
            if settings["tls"]:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=settings["host"].strip("[]"),
                                                               do_handshake_on_connect=False)
                # Publish the wrapped socket before a potentially blocking handshake, so cancel can close it.
                with self.lock:
                    if self.halt.is_set():
                        return
                    self.sock = sock
                sock.do_handshake()
            sock.settimeout(2)
            with self.lock:
                if self.halt.is_set():
                    return
                self.sock = sock
            initial_gga = self.gga() if settings["send_gga"] else None
            pending, chunked = handshake(sock, settings, initial_gga)
            if self.halt.is_set():
                return
            decoder, framing = RTCM(), Chunked() if chunked else None
            last_valid, next_gga = time.monotonic(), 0.0
            self.status("waiting", "Connected; waiting for valid RTCM corrections")
            while not self.halt.is_set():
                if framing is not None and framing.ended:
                    raise StreamError("Correction stream ended")
                now = time.monotonic()
                if settings["send_gga"] and now >= next_gga:
                    gga = self.gga()
                    if gga:
                        sock.sendall(gga)
                    next_gga = now + 10
                if not pending:
                    try:
                        pending = sock.recv(4096)
                    except socket.timeout:
                        if time.monotonic() - last_valid > 30:
                            raise StreamError("No valid RTCM corrections for 30 seconds")
                        continue
                    if not pending:
                        raise StreamError("Correction stream ended")
                received_at = time.monotonic()
                if self.halt.is_set():
                    return
                data = framing.feed(pending) if framing else pending
                pending = b""
                frames = decoder.feed(data)
                with self.lock:
                    if self.halt.is_set():
                        return
                    for frame in frames:
                        if len(self.frames) == self.frames.maxlen:
                            self.dropped += 1
                        self.frames.append((received_at, frame))
                        self.received += len(frame)
                        self.last_received = last_valid = received_at
                if frames:
                    self.status("receiving", "Receiving RTCM corrections")
                elif received_at - last_valid > 30:
                    raise StreamError("Caster is not providing valid RTCM corrections")
        finally:
            sock.close()
