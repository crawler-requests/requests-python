"""WebSocket error and close-code names, matching curl_cffi's module."""
from __future__ import annotations

from ._exceptions import RequestException


class WebSocketError(RequestException):
    """Any WebSocket failure."""


class WebSocketClosed(WebSocketError):
    """The socket was closed while a call expected it open."""


class WebSocketTimeout(WebSocketError):
    """A receive waited longer than the timeout."""


class WsCloseCode:
    """RFC 6455 close codes (curl_cffi's ``WsCloseCode``)."""

    OK = 1000
    GOING_AWAY = 1001
    PROTOCOL_ERROR = 1002
    UNSUPPORTED_DATA = 1003
    ABNORMAL_CLOSURE = 1006
    INVALID_PAYLOAD = 1007
    POLICY_VIOLATION = 1008
    MESSAGE_TOO_BIG = 1009
    MANDATORY_EXTENSION = 1010
    INTERNAL_SERVER_ERROR = 1011
    SERVICE_RESTART = 1012
    TRY_AGAIN_LATER = 1013
    BAD_GATEWAY = 1014
    TLS_HANDSHAKE = 1015


class CurlWsFlag:
    """curl's CURLWS_* frame flags."""

    TEXT = 0x01
    BINARY = 0x02
    PONG = 0x04


class WebSocketRetryStrategy:
    """Retry knobs for a dropped connection (mirrors curl_cffi's dataclass)."""

    def __init__(self, max_retries: int = 0, delay: float = 0, backoff: float = 0,
                 jitter: float = 0) -> None:
        self.max_retries = max_retries
        self.delay = delay
        self.backoff = backoff
        self.jitter = jitter


class AsyncWebSocket:
    """curl_cffi's callback-free async socket wrapper.

    The engine has no async socket, so ``recv`` runs on a thread; the surface
    matches what curl_cffi's ``AsyncWebSocket`` exposes for the common calls.
    """

    def __init__(self, socket: object) -> None:
        self._socket = socket

    async def recv(self) -> str | bytes:
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._socket.recv_str)

    async def recv_json(self) -> object:
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._socket.recv_json)

    def __getattr__(self, name):
        return getattr(self._socket, name)

    async def send(self, payload: str | bytes) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.send, payload)

    async def close(self) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.close)
