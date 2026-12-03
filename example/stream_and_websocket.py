"""ABI 3 in one file: a streamed response, verify=False, and a WebSocket.

    python3 example/stream_and_websocket.py

The stream and verify halves need network access; the WebSocket half needs a
ws:// echo server (the test suite starts one in-process).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests_core as requests  # noqa: E402

# A body read through ABI 3's chunk callback. `stream=True` returns after the
# body completes, but the bytes were decoded as they arrived rather than after
# one whole-response JSON string.
with requests.Session(profile="chrome150") as session:
    r = session.get("https://tls.peet.ws/api/all", stream=True)
    echo = r.json()
    print("stream:", r.status_code, r.version_text, "bytes:", len(r.content))
    print("ja4:", echo["tls"]["ja4"])

# verify=False is ABI 3's `insecure` key: the certificate chain and hostname
# checks are skipped; the TLS ClientHello is the one a verifying client sends.
r = requests.get("https://self-signed.badssl.com/", verify=False, timeout=10)
print("verify=False:", r.status_code, "bytes:", len(r.content))

# A WebSocket upgrade carries the profile's ClientHello. Point `url` at any
# wss echo service to run it.
# with requests.Session() as session:
#     socket = session.websocket("wss://echo.websocket.org")
#     socket.send_text("hello")
#     print(socket.recv())          # {"kind": "text", "body": "hello", ...}
#     socket.close()
