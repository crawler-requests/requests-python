"""A tiny HTTP server the tests run against, so most checks need no network."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BINARY = b"\x00\x01\x02\xff\xfe binary"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Disable Nagle and the delayed-ACK interaction on loopback: without this
    # every request/response pair costs ~40 ms (the standard delayed-ACK tick),
    # which would dominate any timing a test measures.
    disable_nagle_algorithm = True

    def _send(self, status, body=b"", content_type="text/plain; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in extra or []:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/redirect":
            self._send(302, extra=[("Location", "/index.html")])
        elif path == "/redirect/2":
            self._send(302, extra=[("Location", "/redirect")])
        elif path == "/redirect/loop":
            self._send(302, extra=[("Location", "/redirect/loop")])
        elif path == "/binary":
            self._send(200, BINARY, content_type="application/octet-stream")
        elif path in ("/", "/index.html"):
            self._send(200, b"hello from requests-core")
        elif path == "/echo":
            self._echo(b"")
        elif path == "/cookie-attrs":
            # Attributes the jar must keep: path scope, Secure, HttpOnly, expiry.
            self._send(200, b"set", extra=[
                ("Set-Cookie", "sid=abc123; Path=/; HttpOnly; SameSite=Lax"),
                ("Set-Cookie", "theme=dark; Path=/; Secure; Max-Age=3600"),
            ])
        elif path == "/cookie":
            # Two cookies, one with a path so the jar keeps both.
            self._send(200, b"set", extra=[("Set-Cookie", "sid=abc123; Path=/"),
                                           ("Set-Cookie", "theme=dark; Path=/")])
        elif path == "/multi-header":
            # Two distinct headers of the same name exercise the merge rule.
            self._send(200, b"", extra=[("X-Multi", "first"), ("X-Multi", "second")])
        elif path == "/status/204":
            self._send(204)
        elif path == "/status/404":
            self._send(404, b"not found")
        elif path == "/status/500":
            self._send(500, b"boom")
        elif path == "/multi-line":
            # Two lines exercise Response.iter_lines.
            self._send(200, b"first\nsecond\n", content_type="text/plain")
        elif path == "/latin1":
            # A body that is not UTF-8 and names its charset.
            self._send(200, "café".encode("latin-1"),
                       content_type="text/plain; charset=latin-1")
        elif path == "/no-charset":
            # No charset in Content-Type, so `default_encoding` decides.
            self._send(200, b"hello from requests-core", content_type="text/plain")
        elif path == "/charset":
            self._send(200, b'{"ok": true}', content_type="application/json; charset=utf-8")
        else:
            self._send(404, b"not found")

    def _echo(self, body):
        payload = json.dumps({
            "method": self.command,
            "path": self.path,
            "headers": {name.lower(): value for name, value in self.headers.items()},
            "body": body.decode("utf-8", "replace"),
        }).encode()
        self._send(200, payload, content_type="application/json")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self._echo(body)

    def do_PUT(self):
        self.do_POST()

    def do_PATCH(self):
        self.do_POST()

    def do_DELETE(self):
        self._echo(b"")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_TRACE(self):
        self._echo(b"")

    def do_QUERY(self):
        length = int(self.headers.get("Content-Length") or 0)
        self._echo(self.rfile.read(length) if length else b"")

    def do_OPTIONS(self):
        self._send(200, b"", extra=[("Allow", "GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS")])

    def log_message(self, *args):
        pass


class Server:
    def __init__(self) -> None:
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self._httpd.server_address[1]

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
