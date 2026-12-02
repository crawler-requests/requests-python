"""ABI 3 in one file: a streamed download and a WebSocket echo.

    python3 example/stream_and_websocket.py

The stream half needs any large URL; the WebSocket half needs a ws:// echo
server (the test suite starts one in-process, this script does not).
"""
import requests_core as requests

# A body read through the chunk callback. stream=True returns once the body is
# complete, but the bytes were decoded as they arrived rather than after one
# whole-response JSON string.
with requests.Session(profile="chrome150") as session:
    r = session.get("https://tls.peet.ws/api/all", stream=True)
    print("stream status:", r.status_code, "bytes:", len(r.content))

# verify=False is ABI 3's insecure key: the certificate chain and hostname are
# not checked, the TLS ClientHello is unchanged.
with requests.Session(profile="chrome150", verify=False) as session:
    r = session.get("https://self-signed.badssl.com/")
    print("insecure status:", r.status_code)

# A WebSocket upgrade carries the profile's ClientHello. Point `url` at any
# wss echo service to run it.
# with requests.Session() as session:
#     socket = session.websocket("wss://echo.websocket.org")
#     socket.send_text("hello")
#     print(socket.recv())
#     socket.close()
