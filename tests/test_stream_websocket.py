"""ABI 3: streaming responses and WebSocket, against a local server."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


# ---------------------------------------------------------------------------
# Streaming
# ---------------------------------------------------------------------------

def test_stream_returns_the_head_and_the_full_body(server):
    with rc.Session() as session:
        r = session.get(f"{server.base}/index.html", stream=True)
        assert r.status_code == 200
        assert r.text == "hello from requests-core"
        assert r.headers["content-type"].startswith("text/plain")


def test_stream_binary_body_decodes_to_bytes(server):
    from tests.server import BINARY

    with rc.Session() as session:
        r = session.get(f"{server.base}/binary", stream=True)
        assert r.content == BINARY


def test_stream_follows_redirects_and_reports_final_url(server):
    with rc.Session() as session:
        r = session.get(f"{server.base}/redirect", stream=True)
        assert r.status_code == 200
        assert r.url.endswith("/index.html")


def test_stream_reads_a_large_body_in_chunks(server):
    payload = b"x" * (3 * 64 * 1024)
    # A body larger than one callback chunk proves the loop drains fully.
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", body=payload, stream=True)
        assert r.status_code == 200
        assert json.loads(r.text)["body"] == payload.decode()


def test_stream_carries_request_headers(server):
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", headers={"X-Stream": "1"},
                         json={"a": 1}, stream=True)
        echo = json.loads(r.text)
        assert echo["headers"]["x-stream"] == "1"
        assert echo["headers"]["content-type"] == "application/json"


def test_stream_keeps_session_cookies(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        r = session.get(f"{server.base}/echo", stream=True)
        assert "sid=abc123" in json.loads(r.text)["headers"]["cookie"]


def test_stream_errors_surface_engine_message():
    with rc.Session() as session:
        with pytest.raises(rc.RciError):
            session.get("http://127.0.0.1:9/", stream=True)


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------

class _WebSocketHandler(BaseHTTPRequestHandler):
    """The smallest RFC 6455 server: one text echo, then a close."""

    protocol_version = "HTTP/1.1"

    def do_GET(self):
        key = self.headers.get("Sec-WebSocket-Key") or ""
        accept = self._accept(key)
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        # Read one client frame, echo its payload back at the same opcode.
        head = self._read(2)
        opcode = head[0] & 0x0F
        masked = head[1] & 0x80
        length = head[1] & 0x7F
        if length == 126:
            length = int.from_bytes(self._read(2), "big")
        elif length == 127:
            length = int.from_bytes(self._read(8), "big")
        mask = self._read(4) if masked else b"\0\0\0\0"
        payload = bytearray(self._read(length))
        if masked:
            for index in range(len(payload)):
                payload[index] ^= mask[index % 4]
        self.wfile.write(self._frame(opcode, bytes(payload)))
        # A close frame ends the session.
        self.wfile.write(self._frame(0x8, b""))

    def log_message(self, *args):
        pass

    def _read(self, count):
        data = b""
        while len(data) < count:
            chunk = self.rfile.read(count - len(data))
            if not chunk:
                return data
            data += chunk
        return data

    @staticmethod
    def _accept(key):
        import base64
        import hashlib

        return base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()

    @staticmethod
    def _frame(opcode, payload):
        length = len(payload)
        first = bytes([0x80 | opcode])
        if length < 126:
            return first + bytes([length]) + payload
        if length < 65536:
            return first + bytes([126]) + length.to_bytes(2, "big") + payload
        return first + bytes([127]) + length.to_bytes(8, "big") + payload


@pytest.fixture(scope="module")
def ws_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _WebSocketHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"ws://127.0.0.1:{httpd.server_address[1]}/echo"
    httpd.shutdown()
    httpd.server_close()


def test_websocket_echoes_a_text_frame(ws_server):
    with rc.Session() as session:
        with session.websocket(ws_server) as socket:
            socket.send_text("hello")
            payload, flags = socket.recv()
            assert flags & rc.CurlWsFlag.TEXT
            assert payload == b"hello"
            assert socket.recv()[1] & rc.CurlWsFlag.CLOSE


def test_websocket_echoes_a_binary_frame(ws_server):
    with rc.Session() as session:
        with session.websocket(ws_server) as socket:
            socket.send_bytes(b"\x00\x01\xff")
            payload, flags = socket.recv()
            assert flags & rc.CurlWsFlag.BINARY
            assert payload == b"\x00\x01\xff"


def test_websocket_send_dispatch_on_type(ws_server):
    with rc.Session() as session:
        with session.websocket(ws_server) as socket:
            socket.send("as text")
            assert socket.recv()[1] & rc.CurlWsFlag.TEXT


def test_websocket_open_to_an_unreachable_host_raises():
    # The handshake itself fails before a socket exists, and the engine's
    # connection error is what the caller sees.
    with rc.Session() as session:
        with pytest.raises(rc.RciError, match="Connect"):
            session.websocket("ws://127.0.0.1:9/")


def test_send_on_a_handle_with_no_socket_is_refused():
    with rc.Session() as session:
        socket = rc.WebSocket(session._handle)
        with pytest.raises(rc.RciError, match="no open WebSocket"):
            socket.send_text("x")


def test_websocket_close_is_idempotent(ws_server):
    with rc.Session() as session:
        socket = session.websocket(ws_server)
        socket.close()
        socket.close()  # a second close is a no-op
